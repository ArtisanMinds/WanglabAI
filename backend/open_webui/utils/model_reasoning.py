"""Deployment-specific effort maps using the native DSH profile vocabulary."""

import json
import os

REASONING_LEVELS = ("off", "minimal", "low", "medium", "high", "xhigh", "max")
MODEL_REASONING_OVERRIDES = json.loads(os.environ.get("WANGLAB_MODEL_REASONING_OVERRIDES", "{}"))
if not isinstance(MODEL_REASONING_OVERRIDES, dict):
    raise ValueError("WANGLAB_MODEL_REASONING_OVERRIDES must be an object keyed by provider/model")

# Ark's OpenAI-compatible endpoint accepts the Seed 2.1 reasoning controls as
# ``reasoning_effort`` (low/medium/high).  The adapter adds the corresponding
# ``thinking.type`` switch; keep the provider tag separate from protocol choice.
_DOUBAO_REASONING = {"off": None, "low": "low", "medium": "medium", "high": "high"}


def model_reasoning_efforts(provider: str | None, model_id: str) -> dict | bool | None:
    """Return an explicitly configured map; missing models use pi-ai's catalog."""
    value = MODEL_REASONING_OVERRIDES.get(f"{provider}/{model_id}")
    if value is None and provider in {"doubao", "volcengine", "bytedance"} and model_id == "doubao-seed-2.1-pro":
        return dict(_DOUBAO_REASONING)
    if value is None or value is False:
        return value
    if not isinstance(value, dict) or not value or any(
        key not in REASONING_LEVELS or (wire is None and key != "off")
        or (wire is not None and (not isinstance(wire, str) or not wire))
        for key, wire in value.items()
    ):
        raise ValueError(f"Invalid reasoning efforts for {provider}/{model_id}")
    return dict(value)
