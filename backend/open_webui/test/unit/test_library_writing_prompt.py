from open_webui.utils.library.writing_prompt import WRITING_AGENT_PROMPT
from open_webui.utils.library.writing_tools import dsh_writing_tools


def test_writing_prompt_reaches_the_model_through_the_tool_descriptions():
    tools = {tool["name"]: tool for tool in dsh_writing_tools({"type": "openwebui"})}
    assert set(tools) == {"writing_files", "writing_read", "writing_edit"}
    assert WRITING_AGENT_PROMPT in tools["writing_files"]["description"]
    assert "Never invent results" in WRITING_AGENT_PROMPT
    assert "Cite only keys that already appear" in WRITING_AGENT_PROMPT
    for tool in tools.values():
        assert tool["executor"]["toolId"] == f"builtin:{tool['name']}"
        assert tool["parameters"]["additionalProperties"] is False
        assert "anyOf" not in str(tool["parameters"]) and "maximum" not in str(tool["parameters"])
