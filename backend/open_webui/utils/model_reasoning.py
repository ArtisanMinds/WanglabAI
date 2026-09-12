"""Deployment-specific effort maps using the native DSH profile vocabulary."""

import json
import os

REASONING_LEVELS = ("off", "minimal", "low", "medium", "high", "xhigh", "max")
MODEL_REASONING_OVERRIDES = json.loads(os.environ.get("WANGLAB_MODEL_REASONING_OVERRIDES", "{}"))
if not isinstance(MODEL_REASONING_OVERRIDES, dict):
    raise ValueError("WANGLAB_MODEL_REASONING_OVERRIDES must be an object keyed by provider/model")


def model_reasoning_efforts(provider: str | None, model_id: str) -> dict | bool | None:
    """Return an explicitly configured map; missing models use pi-ai's catalog."""
    value = MODEL_REASONING_OVERRIDES.get(f"{provider}/{model_id}")
    if value is None or value is False:
        return value
    if not isinstance(value, dict) or not value or any(
        key not in REASONING_LEVELS or (wire is None and key != "off")
        or (wire is not None and (not isinstance(wire, str) or not wire))
        for key, wire in value.items()
    ):
        raise ValueError(f"Invalid reasoning efforts for {provider}/{model_id}")
    return dict(value)
