from open_webui.utils.provider_models import parse_connection_model_entry


def test_openai_alias_entry_keeps_display_name_and_routes_to_provider_id():
    entry = parse_connection_model_entry("", "ChatGPT 4o;gpt-4o")

    assert entry == {
        "provider": "",
        "display_name": "ChatGPT 4o",
        "id": "ChatGPT 4o",
        "name": "ChatGPT 4o",
        "provider_family": "chatgpt",
        "model": "gpt-4o",
    }


def test_single_model_entry_remains_a_direct_provider_id():
    entry = parse_connection_model_entry("", "gpt-4o")

    assert entry["id"] == "gpt-4o"
    assert entry["model"] == "gpt-4o"
