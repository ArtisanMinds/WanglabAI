from open_webui.utils.library.tools import PAPER_QA_PROMPT, surface_instructions
from open_webui.utils.library.writing_prompt import WRITING_AGENT_PROMPT
from open_webui.utils.library.writing_tools import dsh_writing_tools


def test_each_library_conversation_gets_only_its_own_prompt():
    assert surface_instructions(None) is None
    assert surface_instructions({"paper_id": "p"}) == PAPER_QA_PROMPT
    assert surface_instructions({"project_id": "w"}) == WRITING_AGENT_PROMPT
    assert "Never invent results" in WRITING_AGENT_PROMPT
    assert "Cite only keys that already appear" in WRITING_AGENT_PROMPT


def test_writing_tools_describe_only_themselves():
    tools = {tool["name"]: tool for tool in dsh_writing_tools({"type": "openwebui"})}
    assert set(tools) == {"writing_files", "writing_read", "writing_edit"}
    assert WRITING_AGENT_PROMPT not in tools["writing_files"]["description"]
    for tool in tools.values():
        assert tool["executor"]["toolId"] == f"builtin:{tool['name']}"
        assert tool["parameters"]["additionalProperties"] is False
        assert "anyOf" not in str(tool["parameters"]) and "maximum" not in str(tool["parameters"])
