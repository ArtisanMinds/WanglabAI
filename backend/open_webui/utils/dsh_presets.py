from typing import Any, Optional


DSH_AGENT_PRESET_MINIMAL = "minimal"
DSH_AGENT_PRESET_STANDARD = "standard"
DSH_AGENT_PRESET_CREATOR = "cordis"

# The browser surface exposes exactly these three DSH compositions.  The
# public creator label is translated to DSH's native ``cordis`` id only at the
# proxy boundary.
DSH_PUBLIC_AGENT_PRESETS = ("minimal", "standard", "creator")
DSH_WIRE_AGENT_PRESETS = frozenset(
    {DSH_AGENT_PRESET_MINIMAL, DSH_AGENT_PRESET_STANDARD, DSH_AGENT_PRESET_CREATOR}
)


def normalize_dsh_agent_preset(value: Any) -> str:
    """Validate one canonical public or native DSH preset id."""

    candidate = str(value or "").strip().lower()
    if candidate == "creator":
        candidate = DSH_AGENT_PRESET_CREATOR
    if candidate not in DSH_WIRE_AGENT_PRESETS:
        raise ValueError(f"Unsupported DSH agent preset: {value!r}")
    return candidate


def requested_dsh_agent_preset(
    form_data: dict | None, metadata: dict | None
) -> Optional[str]:
    """Return the explicitly requested canonical preset, if any."""
    form_data = form_data or {}
    metadata = metadata or {}
    for source in (form_data, metadata):
        value = source.get("agentPreset")
        if value is not None and str(value).strip():
            return normalize_dsh_agent_preset(value)
    return None
