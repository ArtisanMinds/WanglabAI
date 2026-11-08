import copy

import pytest

from open_webui.utils.model_connection_migration import split_mixed_image_connection


def test_mixed_connection_preserves_routes_and_moves_chat():
    configs = {
        "1": {"api_type": "openai", "enable": True, "image_options_transport": "new_api",
              "models": [{"id": "ChatGPT 4o mini", "catalogProvider": "openai"},
                         {"id": "nano-banana-pro", "catalogProvider": "google"},
                         {"id": "grok-image", "catalogProvider": "xai"}]},
        "4": {"api_type": "openai", "enable": True, "models": [{"id": "kimi-k3.1-pro", "catalogProvider": "moonshotai"}]},
    }
    before = copy.deepcopy(configs)
    result = split_mixed_image_connection(configs, ["url"] * 5, ["key"] * 5, 1, 4)
    assert configs == before
    assert result["1"]["api_type"] == "image"
    assert result["1"]["image_options_transport"] == "new_api"
    assert [row["id"] for row in result["1"]["models"]] == ["nano-banana-pro", "grok-image"]
    assert [row["id"] for row in result["4"]["models"]] == ["kimi-k3.1-pro", "ChatGPT 4o mini"]
    assert result["4"]["models"][0]["catalogProvider"] == "moonshotai"


def test_migration_rejects_different_credentials_and_duplicate_models():
    configs = {"0": {"api_type": "openai", "models": [{"id": "gpt-image-2.6-flare"}, {"id": "chat"}]},
               "1": {"api_type": "openai", "models": [{"id": "chat"}]}}
    with pytest.raises(ValueError, match="credentials"):
        split_mixed_image_connection(configs, ["url", "url"], ["a", "b"], 0, 1)
    with pytest.raises(ValueError, match="Duplicate"):
        split_mixed_image_connection(configs, ["url", "url"], ["a", "a"], 0, 1)
