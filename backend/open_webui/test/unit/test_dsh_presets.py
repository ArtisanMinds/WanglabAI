import os

import pytest

os.environ.setdefault("ENABLE_DB_MIGRATIONS", "False")

from open_webui.utils import dsh_presets
from open_webui.utils.dsh_presets import (
    DSH_AGENT_PRESET_MINIMAL,
    DSH_AGENT_PRESET_CREATOR,
    DSH_PUBLIC_AGENT_PRESETS,
    requested_dsh_agent_preset,
    normalize_dsh_agent_preset,
)


def test_wangh_does_not_define_a_preset_default():
    assert not hasattr(dsh_presets, "DSH_DEFAULT_AGENT_PRESET")
    assert not hasattr(dsh_presets, "_default_agent_preset")


def test_ui_modes_map_only_to_shipped_dsh_presets():
    assert requested_dsh_agent_preset({"agentPreset": "minimal"}, {}) == DSH_AGENT_PRESET_MINIMAL
    assert requested_dsh_agent_preset({"agentPreset": "creator"}, {}) == DSH_AGENT_PRESET_CREATOR
    assert set(DSH_PUBLIC_AGENT_PRESETS) == {"minimal", "standard", "creator"}


def test_absent_preset_leaves_the_existing_dsh_session_authoritative():
    assert requested_dsh_agent_preset({}, {}) is None


def test_unknown_ui_mode_is_rejected_instead_of_silently_changing_tools():
    with pytest.raises(ValueError, match="Unsupported DSH agent preset"):
        requested_dsh_agent_preset({"agentPreset": "legacy-super-agent"}, {})


def test_native_creator_id_is_the_only_wire_translation():
    assert normalize_dsh_agent_preset("creator") == DSH_AGENT_PRESET_CREATOR
    assert normalize_dsh_agent_preset("cordis") == DSH_AGENT_PRESET_CREATOR
    with pytest.raises(ValueError, match="Unsupported DSH agent preset"):
        normalize_dsh_agent_preset("PTC")


def test_custom_dsh_preset_ids_are_rejected():
    with pytest.raises(ValueError, match="Unsupported DSH agent preset"):
        normalize_dsh_agent_preset("my-agent")
