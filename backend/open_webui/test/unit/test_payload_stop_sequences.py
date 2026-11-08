import pytest

from open_webui.utils.payload import apply_model_params_to_body_openai


@pytest.mark.parametrize(
    "configured,expected",
    [
        (["结束", "止める", "🙂", "café"], ["结束", "止める", "🙂", "café"]),
        ([r"\n", r"\t", r"\u7ed3\u675f"], ["\n", "\t", "结束"]),
        (["结束" + r"\n", "🙂" + r"\t"], ["结束\n", "🙂\t"]),
        (["STOP", "<|end|>"], ["STOP", "<|end|>"]),
        ([], []),
    ],
)
def test_model_stop_sequences_preserve_unicode_and_decode_escapes(configured, expected):
    params = {"stop": configured}
    body = {"messages": [{"role": "user", "content": "hello"}]}

    result = apply_model_params_to_body_openai(params, body)

    assert result is body
    assert result["stop"] == expected
    assert params == {"stop": configured}


def test_custom_stop_sequences_use_the_same_unicode_conversion():
    body = apply_model_params_to_body_openai(
        {"custom_params": {"stop": '["结束", "\\\\n"]'}}, {}
    )

    assert body["stop"] == ["结束", "\n"]
