/**
 * Client-side token estimation utilities.
 * Uses character-count heuristic for real-time display.
 * Server-side tiktoken is used for accurate budget enforcement.
 */

/**
 * Estimate token count from text using a character-based heuristic.
 * CJK characters ~1.5 tokens each, Latin/spaces ~0.25 tokens each.
 */
export function estimateTokens(text: string): number {
	if (!text) return 0;
	let tokens = 0;
	for (const char of text) {
		const code = char.codePointAt(0) || 0;
		if (code > 0x2e80) {
			tokens += 1.5; // CJK, Japanese, Korean
		} else {
			tokens += 0.25; // Latin, spaces, punctuation, numbers
		}
	}
	return Math.ceil(tokens);
}

/**
 * Format token count for display: "128K", "1.2M", "3500"
 */
export function formatTokenCount(tokens: number): string {
	if (tokens >= 1_000_000) return `${Math.round(tokens / 1_000_000)}M`;
	if (tokens >= 1_000) return `${Math.round(tokens / 1_000)}K`;
	return `${Math.round(tokens)}`;
}
