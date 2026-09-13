"""Bind the configured image models to native image APIs.

Revision ID: a6b7c8d9e0f1
Revises: f4a5b6c7d8e9
"""

from copy import deepcopy
from datetime import datetime, timezone
import json
import time

from alembic import op
import sqlalchemy as sa


revision = "a6b7c8d9e0f1"
down_revision = "f4a5b6c7d8e9"
branch_labels = None
depends_on = None

ROUTES = {
    "gpt-image-2.5": ("gpt-image-2.5", "openai"),
    "gpt-image-2.5-flare": ("gpt-image-2.5-flare", "openai"),
    "gpt-image-2.5-sunburst": ("gpt-image-2.5-sunburst", "openai"),
    "nano-banana-2": ("nano-banana-2", "gemini"),
    "nano-banana-pro": ("nano-banana-pro", "gemini"),
    "grok-image": ("grok-image", "xai"),
    "grok-imagine-image": ("grok-image", "xai"),
}


def upgrade():
    connection = op.get_bind()
    configs = sa.table("config", sa.column("id", sa.Integer()), sa.column("data", sa.JSON()),
                       sa.column("version", sa.Integer()), sa.column("updated_at", sa.DateTime()))
    bindings = {}
    for row in connection.execute(sa.select(configs).with_for_update()).mappings():
        data = deepcopy(row["data"])
        api_configs = (data.get("openai") or {}).get("api_configs") or {}
        changed = False
        for config in api_configs.values():
            entries = config.get("models")
            if not isinstance(entries, list) or not config.get("enable", True):
                continue
            for entry in entries:
                if not isinstance(entry, dict):
                    continue
                source_id = str(entry.get("id") or entry.get("model") or "")
                route = ROUTES.get(source_id)
                if route is None:
                    continue
                upstream, protocol = route
                bindings[source_id] = bindings[upstream] = route
                if entry.get("name"):
                    bindings[entry["name"]] = route
                entry["id"] = upstream
                if "model" in entry:
                    entry["model"] = upstream
                family = "google" if protocol == "gemini" else protocol
                entry["catalogProvider"] = family
                entry["provider_family"] = family
                if protocol == "xai":
                    config["image_options_transport"] = "new_api"
                changed = True
        if changed:
            connection.execute(configs.update().where(configs.c.id == row["id"]).values(
                data=data, version=(row["version"] or 0) + 1,
                updated_at=datetime.now(timezone.utc).replace(tzinfo=None),
            ))
    models = sa.table("model", sa.column("id", sa.Text()), sa.column("meta", sa.Text()),
                      sa.column("base_model_id", sa.Text()), sa.column("params", sa.Text()),
                      sa.column("updated_at", sa.BigInteger()))
    for row in connection.execute(sa.select(models).with_for_update()).mappings():
        meta = json.loads(row["meta"]) if isinstance(row["meta"], str) else dict(row["meta"] or {})
        route = next((bindings[value] for value in (meta.get("catalogModelId"), row["base_model_id"], row["id"])
                      if value in bindings), None)
        if route is None:
            continue
        upstream, protocol = route
        meta.update({"catalogModelId": upstream, "image_api": protocol})
        meta["capabilities"] = {
            **(meta.get("capabilities") or {}),
            "text": True, "vision": True, "is_image_model": True, "output_text": False,
        }
        params = json.loads(row["params"]) if isinstance(row["params"], str) else dict(row["params"] or {})
        for key in ("reasoning_effort", "n", "size", "resolution", "aspect_ratio", "modalities"):
            params.pop(key, None)
        connection.execute(models.update().where(models.c.id == row["id"]).values(
            meta=json.dumps(meta, ensure_ascii=False), params=json.dumps(params, ensure_ascii=False),
            updated_at=int(time.time()),
        ))


def downgrade():
    # Preserve administrator routing and capability edits after migration.
    pass
