import os

os.environ.setdefault("ENABLE_DB_MIGRATIONS", "False")

from open_webui.utils.middleware import handle_responses_streaming_event


def test_incomplete_response_preserves_usage_and_terminal_metadata():
    output, metadata = handle_responses_streaming_event(
        {
            "type": "response.incomplete",
            "response": {
                "id": "resp-incomplete",
                "output": [{"id": "msg-1", "type": "message"}],
                "usage": {"input_tokens": 4, "output_tokens": 9},
            },
        },
        [],
    )

    assert output == [{"id": "msg-1", "type": "message"}]
    assert metadata == {
        "usage": {"input_tokens": 4, "output_tokens": 9},
        "done": True,
        "provider_response_id": "resp-incomplete",
    }
