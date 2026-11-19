"""API keys for the public indexes that supply reference abstracts.

Keys live in the admin config, are sent only to their own index and never appear in tool results,
prompts or responses; the admin API reports only whether each key is saved.
"""
import copy
import logging
import re
from typing import Literal

from pydantic import BaseModel, Field, SecretStr

KEYS = ("openalex", "semantic_scholar")


class ReferenceSourcesUpdate(BaseModel):
    openalex_key: SecretStr = SecretStr("")
    semantic_scholar_key: SecretStr = SecretStr("")
    clear: list[Literal["openalex", "semantic_scholar"]] = Field(default_factory=list, max_length=2)


def load_keys() -> dict[str, str]:
    from open_webui.config import Config
    from open_webui.internal.db import get_db
    try:
        with get_db() as db:
            row = db.query(Config.data["library"]["reference_sources"]).order_by(Config.id.desc()).first()
    except Exception:
        return {}
    value = row[0] if row and isinstance(row[0], dict) else {}
    return {name: str(value.get(name) or "") for name in KEYS if value.get(name)}


def public() -> dict:
    keys = load_keys()
    return {f"{name}_key_saved": bool(keys.get(name)) for name in KEYS}


def save(update: ReferenceSourcesUpdate) -> dict:
    from open_webui import config
    with config.get_db() as db:
        entry = db.query(config.Config).order_by(config.Config.id.desc()).with_for_update().first()
        data = copy.deepcopy(entry.data if entry else config.DEFAULT_CONFIG)
        current = dict(data.setdefault("library", {}).get("reference_sources") or {})
        for name in KEYS:
            key = getattr(update, f"{name}_key").get_secret_value().strip()
            if name in update.clear:
                current.pop(name, None)
            elif key:
                current[name] = key
        data["library"]["reference_sources"] = current
        config.CONFIG_DATA, config.CONFIG_VERSION = config._save_to_db_in_session(db, data)
    return public()


_KEY_PARAM = re.compile(r"(api_key=)[^&\s\"']+")


class _RedactKeys(logging.Filter):
    """httpx logs every request URL; the OpenAlex key travels as a query parameter."""

    def filter(self, record: logging.LogRecord) -> bool:
        if isinstance(record.args, tuple) and any("api_key=" in str(arg) for arg in record.args):
            record.args = tuple(_KEY_PARAM.sub(r"\1***", str(arg)) if "api_key=" in str(arg) else arg
                                for arg in record.args)
        return True


logging.getLogger("httpx").addFilter(_RedactKeys())
