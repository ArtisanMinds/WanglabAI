#!/usr/bin/env python3
"""Copy a candidate's managed model directory without copying its secrets.

This is deliberately a host-side, explicit migration utility.  It only moves
administrator model presentation records and the connection fields that define
the native DSH wire protocol.  The destination always retains its own New API
endpoint and credential, its users, chats, projects, workspaces, and grants.

The command is restricted to isolated ``wanglabai-candidate``/``wanglabai-rc*``
Compose projects.  It must never be used against the production ``open-webui``
container.
"""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
from typing import Any

SAFE_PROJECT = re.compile(r"^wanglabai-(?:candidate|rc[0-9]+)$")


# This runs inside the source WebUI container.  It never serializes URLs,
# keys, headers, terminal connections, users, conversations, or source user/
# group grants. The only visibility value crossing previews is whether the
# administrator made a catalog-owned model public to every user.
SOURCE_EXPORTER = r"""
import json

from open_webui.config import get_config
from open_webui.models.models import Models

ALLOWED_CONNECTION_FIELDS = {
    "api_type", "auth_type", "connection_type", "enable", "model_ids",
    "models", "prefix_id", "tags",
}

def clone_json(value):
    return json.loads(json.dumps(value, ensure_ascii=False))

config = get_config()
openai = config.get("openai") if isinstance(config, dict) else {}
openai = openai if isinstance(openai, dict) else {}
raw_configs = openai.get("api_configs")
raw_configs = raw_configs if isinstance(raw_configs, dict) else {}
api_configs = {}
for raw_index, raw_connection in raw_configs.items():
    index = str(raw_index)
    if not index.isdecimal() or not isinstance(raw_connection, dict):
        continue
    api_configs[index] = {
        key: clone_json(raw_connection[key])
        for key in ALLOWED_CONNECTION_FIELDS
        if key in raw_connection
    }

models = []
for source in Models.get_all_models():
    item = source.model_dump()
    exported = {
        key: clone_json(item.get(key))
        for key in ("id", "base_model_id", "name", "meta", "params", "price", "is_active")
    }
    # Public visibility describes catalog intent, not a source user. Do not
    # serialize direct user or group grants into another preview database.
    exported["public_read"] = any(
        isinstance(grant, dict)
        and grant.get("principal_type") == "user"
        and grant.get("principal_id") == "*"
        and grant.get("permission") == "read"
        for grant in item.get("access_grants") or []
    )
    models.append(exported)

print(json.dumps({"api_configs": api_configs, "models": models}, ensure_ascii=False))
"""


# This runs inside the destination WebUI container.  ``OPENAI_API_*`` comes
# from that container's own environment and never crosses the host process or
# source container.  The service principal has no auth row, so it cannot log
# in; it only gives globally managed model records a local durable owner.
TARGET_IMPORTER = r"""
import copy
import json
import os
import sys
import time
import uuid

from open_webui.config import get_config, save_config
from open_webui.internal.db import get_db_context
from open_webui.models.access_grants import AccessGrant
from open_webui.models.models import Model
from open_webui.models.users import User

SYSTEM_OWNER_ID = "wangh-managed-model-catalog"
SYSTEM_OWNER_EMAIL = "wangh-model-catalog@invalid.local"
ALLOWED_CONNECTION_FIELDS = {
    "api_type", "auth_type", "connection_type", "enable", "model_ids",
    "models", "prefix_id", "tags",
}

def clone_json(value):
    return json.loads(json.dumps(value, ensure_ascii=False))

def clean_connections(value):
    if not isinstance(value, dict):
        raise RuntimeError("catalog payload has no api_configs object")
    result = {}
    for raw_index, raw_connection in value.items():
        index = str(raw_index)
        if not index.isdecimal() or not isinstance(raw_connection, dict):
            continue
        result[index] = {
            key: clone_json(raw_connection[key])
            for key in ALLOWED_CONNECTION_FIELDS
            if key in raw_connection
        }
    if not result:
        raise RuntimeError("catalog payload has no provider connections")
    return result

def clean_models(value):
    if not isinstance(value, list):
        raise RuntimeError("catalog payload has no models list")
    result = []
    for raw in value:
        if not isinstance(raw, dict):
            continue
        model_id = str(raw.get("id") or "").strip()
        name = str(raw.get("name") or model_id).strip()
        if not model_id or not name:
            continue
        meta = raw.get("meta") if isinstance(raw.get("meta"), dict) else {}
        params = raw.get("params") if isinstance(raw.get("params"), dict) else {}
        price = raw.get("price") if isinstance(raw.get("price"), dict) else None
        base_model_id = raw.get("base_model_id")
        result.append({
            "id": model_id,
            "base_model_id": str(base_model_id).strip() if base_model_id else None,
            "name": name,
            "meta": clone_json(meta),
            "params": clone_json(params),
            "price": clone_json(price) if price is not None else None,
            "is_active": bool(raw.get("is_active", True)),
            "public_read": bool(raw.get("public_read", False)),
        })
    if not result:
        raise RuntimeError("catalog payload has no valid managed models")
    return result

payload = json.load(sys.stdin)
api_configs = clean_connections(payload.get("api_configs"))
models = clean_models(payload.get("models"))
slot_count = max(int(index) for index in api_configs) + 1
if slot_count > 32:
    raise RuntimeError("catalog payload requests too many provider slots")

base_url = str(os.environ.get("OPENAI_API_BASE_URL") or "").strip().rstrip("/")
api_key = str(os.environ.get("OPENAI_API_KEY") or "").strip()
if not base_url or not api_key:
    raise RuntimeError("destination OPENAI_API_BASE_URL and OPENAI_API_KEY are required")

config = copy.deepcopy(get_config())
openai = config.get("openai")
if not isinstance(openai, dict):
    openai = {}
    config["openai"] = openai
openai["api_base_urls"] = [base_url] * slot_count
openai["api_keys"] = [api_key] * slot_count
openai["api_configs"] = api_configs
if not save_config(config):
    raise RuntimeError("could not save destination provider configuration")

# PersistentConfig mirrors these values into Redis.  Write the destination's
# own key only inside the destination container so the next WebUI process sees
# the same route directory immediately after restart.
redis_url = str(os.environ.get("REDIS_URL") or os.environ.get("WEBSOCKET_REDIS_URL") or "").strip()
if redis_url:
    import redis
    prefix = str(os.environ.get("REDIS_KEY_PREFIX") or "open-webui").strip()
    client = redis.Redis.from_url(redis_url, decode_responses=True)
    try:
        with client.pipeline(transaction=True) as pipeline:
            for key, value in {
                "OPENAI_API_BASE_URLS": openai["api_base_urls"],
                "OPENAI_API_KEYS": openai["api_keys"],
                "OPENAI_API_CONFIGS": openai["api_configs"],
            }.items():
                pipeline.set(
                    f"{prefix}:config:{key}",
                    json.dumps(value, ensure_ascii=False, separators=(",", ":")),
                )
            pipeline.execute()
    finally:
        client.close()

now = int(time.time())
inserted = 0
updated = 0
skipped = 0
public_grants_added = 0
public_grants_removed = 0
with get_db_context() as db:
    owner = db.query(User).filter(User.id == SYSTEM_OWNER_ID).one_or_none()
    if owner is None:
        db.add(User(
            id=SYSTEM_OWNER_ID,
            name="WangH Managed Model Catalog",
            email=SYSTEM_OWNER_EMAIL,
            role="admin",
            profile_image_url="/favicon.png",
            info={"wangh_system_principal": True},
            settings={},
            last_active_at=now,
            created_at=now,
            updated_at=now,
        ))

    for item in models:
        existing = db.query(Model).filter(Model.id == item["id"]).one_or_none()
        if existing is not None and existing.user_id != SYSTEM_OWNER_ID:
            # A model created directly in the target takes precedence.  The
            # utility may be rerun safely without replacing local admin work.
            skipped += 1
            continue
        values = {
            **{key: value for key, value in item.items() if key != "public_read"},
            "user_id": SYSTEM_OWNER_ID,
            "updated_at": now,
        }
        if existing is None:
            db.add(Model(**{**values, "created_at": now}))
            inserted += 1
        else:
            for key, value in values.items():
                setattr(existing, key, value)
            updated += 1

        public_grant = (
            db.query(AccessGrant)
            .filter(
                AccessGrant.resource_type == "model",
                AccessGrant.resource_id == item["id"],
                AccessGrant.principal_type == "user",
                AccessGrant.principal_id == "*",
                AccessGrant.permission == "read",
            )
            .one_or_none()
        )
        if item["public_read"] and public_grant is None:
            db.add(AccessGrant(
                id=str(uuid.uuid4()),
                resource_type="model",
                resource_id=item["id"],
                principal_type="user",
                principal_id="*",
                permission="read",
                created_at=now,
            ))
            public_grants_added += 1
        elif not item["public_read"] and public_grant is not None:
            db.delete(public_grant)
            public_grants_removed += 1
    db.commit()

print(json.dumps({
    "connectionSlots": slot_count,
    "modelsInserted": inserted,
    "modelsUpdated": updated,
    "modelsSkipped": skipped,
    "publicReadGrantsAdded": public_grants_added,
    "publicReadGrantsRemoved": public_grants_removed,
}, ensure_ascii=False))
"""


def _run(command: list[str], *, input_data: bytes | None = None) -> bytes:
    completed = subprocess.run(
        command,
        input=input_data,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        check=False,
    )
    if completed.returncode == 0:
        return completed.stdout
    message = completed.stderr.decode("utf-8", "replace").strip()
    raise RuntimeError(message or f"command failed: {' '.join(command[:3])}")


def _labels(container: str) -> dict[str, str]:
    raw = _run(["docker", "inspect", "--format", "{{json .Config.Labels}}", container])
    try:
        labels = json.loads(raw)
    except json.JSONDecodeError as error:
        raise RuntimeError(f"could not read Docker labels for {container}") from error
    return labels if isinstance(labels, dict) else {}


def _assert_candidate_webui(container: str) -> None:
    labels = _labels(container)
    project = str(labels.get("com.docker.compose.project") or "")
    service = str(labels.get("com.docker.compose.service") or "")
    if service != "webui" or not SAFE_PROJECT.fullmatch(project):
        raise RuntimeError(
            f"refusing non-candidate WebUI container {container!r} ({project}/{service})"
        )


def _container_python(
    container: str, source: str, *, input_data: bytes | None = None
) -> bytes:
    return _run(
        [
            "docker",
            "exec",
            "--user",
            "user",
            "-i",
            container,
            "env",
            "ENABLE_DB_MIGRATIONS=False",
            "PYTHONPATH=/app/backend",
            "python3",
            "-c",
            source,
        ],
        input_data=input_data,
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", default="wanglabai-rc11-webui")
    parser.add_argument("--target", default="wanglabai-rc12-webui")
    parser.add_argument(
        "--no-restart",
        action="store_true",
        help="write the isolated catalog without restarting the destination WebUI",
    )
    args = parser.parse_args(argv)
    if args.source == args.target:
        parser.error("source and target must be different containers")

    _assert_candidate_webui(args.source)
    _assert_candidate_webui(args.target)
    payload = _container_python(args.source, SOURCE_EXPORTER)
    summary_raw = _container_python(args.target, TARGET_IMPORTER, input_data=payload)
    try:
        summary = json.loads(summary_raw)
    except json.JSONDecodeError as error:
        raise RuntimeError(
            "destination catalog import returned invalid JSON"
        ) from error

    if not args.no_restart:
        _run(["docker", "restart", args.target])
        summary["restarted"] = True
    print(json.dumps(summary, ensure_ascii=False, sort_keys=True))
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (OSError, RuntimeError, subprocess.SubprocessError) as error:
        print(f"managed model catalog: {error}", file=sys.stderr)
        raise SystemExit(1)
