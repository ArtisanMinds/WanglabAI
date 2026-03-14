/**
 * Model context limits — frontend mirror of backend context_limits.py.
 * Used for real-time token budget display in the chat input.
 */

type ContextLimits = { max: number; recommended: number };

// [regex, max_tokens, recommended_tokens] — first match wins
const MODEL_PATTERNS: [RegExp, number, number][] = [
	// Claude family
	[/claude.*haiku/i, 200_000, 100_000],
	[/claude.*sonnet/i, 128_000, 64_000],
	[/claude.*opus/i, 50_000, 50_000],
	// Gemini family
	[/gemini.*3\.1/i, 256_000, 128_000],
	[/gemini.*2\.5/i, 512_000, 256_000],
	// GPT family
	[/gpt.*5\.4/i, 768_000, 256_000],
	[/gpt.*5\.2/i, 256_000, 128_000],
	[/gpt.*5\.1/i, 256_000, 128_000],
	[/gpt.*5/i, 256_000, 128_000],
	[/gpt.*4\.1/i, 128_000, 64_000],
	[/gpt.*4o/i, 128_000, 64_000],
	// o-series
	[/o3/i, 200_000, 100_000],
	[/o4/i, 200_000, 100_000],
	// Grok
	[/grok.*4/i, 256_000, 128_000],
	[/grok.*3/i, 131_000, 64_000],
	// DeepSeek
	[/deepseek/i, 128_000, 64_000],
	// Qwen
	[/qwen/i, 128_000, 64_000],
	// GLM
	[/glm/i, 128_000, 64_000],
	// Kimi
	[/kimi/i, 128_000, 64_000],
	// Default fallback
	[/./, 128_000, 64_000]
];

const ROUTING_PREFIXES = [
	'reverse.',
	'server2.',
	'S3.',
	's3.',
	'TBAI.',
	'tbai.',
	'B4U.',
	'b4u.',
	'x666.',
	'hlwy.',
	'kkyyxx.',
	'xmdbd.',
	'sdwfger.',
	'xiangcao.',
	'aioec.',
	'aiapi.',
	'privnode.',
	'gyapi.',
	'V.',
	'elysia.',
	'baozi.',
	'ThatAPI.',
	'net-',
	'asdasd.',
	'openai_deepresearch.',
	'openai_responses.',
	'openai_image_generation.',
	'claude_messages.',
	'chat_model_integration.',
	'gemini_chat.',
	'grok_chat.',
	'deepseek_chat.'
];

function stripPrefix(modelId: string): string {
	for (const prefix of ROUTING_PREFIXES) {
		if (modelId.startsWith(prefix)) return modelId.slice(prefix.length);
	}
	return modelId;
}

export function getContextLimits(modelId: string): ContextLimits {
	if (!modelId) return { max: 128_000, recommended: 64_000 };
	const clean = stripPrefix(modelId).toLowerCase();
	for (const [pattern, max, recommended] of MODEL_PATTERNS) {
		if (pattern.test(clean)) return { max, recommended };
	}
	return { max: 128_000, recommended: 64_000 };
}
