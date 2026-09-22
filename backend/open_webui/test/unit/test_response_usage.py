import unittest
from unittest.mock import patch

from open_webui.utils.credit.usage import Calculator
from open_webui.utils.response import merge_usage, normalize_usage


class NormalizeUsageTest(unittest.TestCase):
    def assert_buckets(
        self,
        usage,
        *,
        uncached_input,
        cache_read,
        cache_write,
        output,
        reasoning,
        total=None,
    ):
        self.assertEqual(usage["uncached_input_tokens"], uncached_input)
        self.assertEqual(usage["cache_read_tokens"], cache_read)
        self.assertEqual(usage["cache_write_tokens"], cache_write)
        self.assertEqual(usage["output_tokens"], output)
        self.assertEqual(usage["reasoning_tokens"], reasoning)
        if total is None:
            self.assertNotIn("total_tokens", usage)
        else:
            self.assertEqual(usage["total_tokens"], total)

    def test_openai_responses_input_includes_cached_tokens(self):
        usage = normalize_usage(
            {
                "input_tokens": 100,
                "output_tokens": 30,
                "total_tokens": 130,
                "input_tokens_details": {"cached_tokens": 40},
                "output_tokens_details": {"reasoning_tokens": 12},
            }
        )

        self.assertEqual(usage["input_tokens"], 100)
        self.assert_buckets(
            usage,
            uncached_input=60,
            cache_read=40,
            cache_write=0,
            output=30,
            reasoning=12,
            total=130,
        )

    def test_deepseek_prompt_includes_cache_hits(self):
        usage = normalize_usage(
            {
                "prompt_tokens": 100,
                "completion_tokens": 20,
                "prompt_cache_hit_tokens": 70,
                "prompt_cache_miss_tokens": 30,
                "completion_tokens_details": {"reasoning_tokens": 15},
            }
        )

        self.assert_buckets(
            usage,
            uncached_input=30,
            cache_read=70,
            cache_write=0,
            output=20,
            reasoning=15,
        )

    def test_openai_nested_cache_write_tokens_are_separate_from_uncached_input(self):
        for input_key, output_key, details_key in (
            ("prompt_tokens", "completion_tokens", "prompt_tokens_details"),
            ("input_tokens", "output_tokens", "input_tokens_details"),
        ):
            with self.subTest(details_key=details_key):
                usage = normalize_usage(
                    {
                        input_key: 115,
                        output_key: 7,
                        "total_tokens": 122,
                        details_key: {"cached_tokens": 80, "cache_write_tokens": 10},
                    }
                )
                self.assert_buckets(
                    usage,
                    uncached_input=25,
                    cache_read=80,
                    cache_write=10,
                    output=7,
                    reasoning=0,
                    total=122,
                )
                self.assertEqual(normalize_usage(usage), usage)

    def test_anthropic_reported_total_is_not_recomputed(self):
        usage = normalize_usage(
            {
                "input_tokens": 25,
                "output_tokens": 7,
                "total_tokens": 32,
                "cache_read_input_tokens": 80,
                "cache_creation_input_tokens": 10,
            }
        )

        self.assertEqual(usage["input_tokens"], 25)
        self.assert_buckets(
            usage,
            uncached_input=25,
            cache_read=80,
            cache_write=10,
            output=7,
            reasoning=0,
            total=32,
        )
        self.assertEqual(normalize_usage(usage), usage)

    def test_anthropic_openai_translation_uses_inclusive_prompt(self):
        usage = normalize_usage(
            {
                "prompt_tokens": 115,
                "completion_tokens": 7,
                "prompt_tokens_details": {
                    "cached_tokens": 80,
                    "cached_tokens_write": 10,
                },
            }
        )

        self.assert_buckets(
            usage,
            uncached_input=25,
            cache_read=80,
            cache_write=10,
            output=7,
            reasoning=0,
        )

    def test_gemini_raw_usage_separates_cached_and_thought_tokens(self):
        usage = normalize_usage(
            {
                "promptTokenCount": 50,
                "candidatesTokenCount": 10,
                "thoughtsTokenCount": 5,
                "cachedContentTokenCount": 30,
                "totalTokenCount": 65,
            }
        )

        self.assertEqual(usage["input_tokens"], 50)
        self.assert_buckets(
            usage,
            uncached_input=20,
            cache_read=30,
            cache_write=0,
            output=15,
            reasoning=5,
            total=65,
        )

    def test_dsh_native_token_usage_keeps_input_bucket_disjoint(self):
        # DSH's TokenUsage uses camelCase and ``inputTokens`` is already the
        # OpenAI-compatible projection.
        usage = normalize_usage(
            {
                "inputTokens": 10,
                "cacheReadTokens": 4,
                "cacheWriteTokens": 1,
                "outputTokens": 6,
                "reasoningTokens": 2,
                "totalTokens": 21,
            }
        )

        self.assertEqual(usage["input_tokens"], 15)
        self.assertEqual(usage["prompt_tokens"], 15)
        self.assert_buckets(
            usage,
            uncached_input=10,
            cache_read=4,
            cache_write=1,
            output=6,
            reasoning=2,
            total=21,
        )

    def test_dsh_token_usage_projection_keeps_uncached_input_with_cache_buckets(self):
        # Session projections expose the same DSH disjoint buckets with the
        # explicit ``uncachedInputTokens`` name. It must not fall through to
        # the OpenAI-compatible zero-input default.
        usage = normalize_usage(
            {
                "uncachedInputTokens": 10,
                "cacheReadTokens": 4,
                "cacheWriteTokens": 1,
                "outputTokens": 6,
            }
        )

        self.assertEqual(usage["input_tokens"], 15)
        self.assertEqual(usage["prompt_tokens"], 15)
        self.assert_buckets(
            usage,
            uncached_input=10,
            cache_read=4,
            cache_write=1,
            output=6,
            reasoning=0,
        )

    def test_completion_usage_preserves_canonical_buckets(self):
        from open_webui.utils.credit.models import CompletionUsage

        usage = CompletionUsage.model_validate(
            {
                "input_tokens": 100,
                "input_tokens_details": {
                    "cached_tokens": 40,
                    "cached_tokens_write": 10,
                },
                "output_tokens": 25,
                "output_tokens_details": {"reasoning_tokens": 5},
            }
        )

        self.assertEqual(usage.prompt_tokens, 100)
        self.assertEqual(usage.completion_tokens, 25)
        self.assertEqual(usage.uncached_input_tokens, 50)
        self.assertEqual(usage.cache_read_tokens, 40)
        self.assertEqual(usage.cache_write_tokens, 10)
        self.assertEqual(usage.reasoning_tokens, 5)
        self.assertIsNone(usage.total_tokens)

    def test_missing_optional_fields_produce_zero_buckets(self):
        usage = normalize_usage({"completion_tokens": 4})

        self.assert_buckets(
            usage,
            uncached_input=0,
            cache_read=0,
            cache_write=0,
            output=4,
            reasoning=0,
        )

    def test_reported_total_survives_when_provider_omits_buckets(self):
        usage = normalize_usage({"total_tokens": 23})

        self.assert_buckets(
            usage,
            uncached_input=0,
            cache_read=0,
            cache_write=0,
            output=0,
            reasoning=0,
            total=23,
        )

    def test_merge_sums_canonical_and_reasoning_buckets(self):
        usage = merge_usage(
            {
                "input_tokens": 10,
                "output_tokens": 4,
                "input_tokens_details": {"cached_tokens": 6},
                "output_tokens_details": {"reasoning_tokens": 2},
            },
            {
                "input_tokens": 3,
                "output_tokens": 5,
                "cache_read_input_tokens": 7,
                "cache_creation_input_tokens": 2,
                "reasoning_tokens": 1,
            },
        )

        self.assert_buckets(
            usage,
            uncached_input=7,
            cache_read=13,
            cache_write=2,
            output=9,
            reasoning=3,
        )
        self.assertEqual(usage["prompt_tokens"], 13)
        self.assertEqual(usage["completion_tokens"], 9)

    def test_merge_sums_openai_compatibility_aliases_across_calls(self):
        usage = merge_usage(
            {"prompt_tokens": 11, "completion_tokens": 3},
            {"prompt_tokens": 7, "completion_tokens": 5},
        )

        self.assertEqual(usage["prompt_tokens"], 18)
        self.assertEqual(usage["completion_tokens"], 8)
        self.assertEqual(usage["input_tokens"], 18)
        self.assertEqual(usage["output_tokens"], 8)


class EncodingFallbackTest(unittest.TestCase):
    def test_context_estimate_does_not_download_an_encoder(self):
        calculator = Calculator()

        with patch(
            "open_webui.utils.credit.usage.tiktoken.encoding_for_model"
        ) as encoding_for_model:
            encoder = calculator.get_encoder("gpt-4o", allow_download=False)

        self.assertEqual(
            encoder.decode(encoder.encode("offline context")), "offline context"
        )
        encoding_for_model.assert_not_called()

    def test_offline_encoder_is_reversible_and_cached(self):
        calculator = Calculator()

        with patch(
            "open_webui.utils.credit.usage.tiktoken.encoding_for_model",
            side_effect=OSError("offline"),
        ) as encoding_for_model:
            encoder = calculator.get_encoder("unavailable-model")
            cached_encoder = calculator.get_encoder("unavailable-model")

        tokens = encoder.encode("abcd\u4f60\u597def")
        self.assertEqual(encoder.decode(tokens), "abcd\u4f60\u597def")
        self.assertEqual(len(tokens), 4)
        self.assertIs(cached_encoder, encoder)
        encoding_for_model.assert_called_once_with("unavailable-model")


if __name__ == "__main__":
    unittest.main()
