/**
 * Client-side token estimation utilities.
 * These are only for fast UI feedback. Server-side tiktoken remains authoritative.
 */

export const DEFAULT_IMAGE_TOKEN_ESTIMATE = 765;

export function getAttachmentContentType(file: any): string {
	return (
		file?.content_type ??
		file?.file?.meta?.content_type ??
		file?.file?.content_type ??
		file?.meta?.content_type ??
		''
	);
}

export function isImageAttachment(file: any): boolean {
	return file?.type === 'image' || getAttachmentContentType(file).startsWith('image/');
}

export function estimateFileTokens(file: any): number {
	if (!file) return 0;
	if (typeof file === 'string' || Array.isArray(file)) {
		return estimateTokens(file);
	}

	if (isImageAttachment(file)) {
		return DEFAULT_IMAGE_TOKEN_ESTIMATE;
	}

	const serverTokens = Number(file?.file?.data?.estimated_tokens ?? file?.estimated_tokens ?? 0);
	if (Number.isFinite(serverTokens) && serverTokens > 0) {
		return serverTokens;
	}

	return estimateTokens(file?.file?.data?.content ?? file?.content ?? '');
}

/**
 * Estimate token count from text using a lightweight character heuristic.
 */
export function estimateTokens(content: string | Array<Record<string, any>>): number {
	if (!content) return 0;

	if (Array.isArray(content)) {
		let tokens = 0;
		for (const part of content) {
			if (part?.type === 'text' && typeof part.text === 'string') {
				tokens += estimateStringTokens(part.text);
			} else if (part?.type === 'image_url') {
				tokens += DEFAULT_IMAGE_TOKEN_ESTIMATE;
			}
		}
		return tokens;
	}

	if (typeof content !== 'string') return 0;
	return estimateStringTokens(content);
}

function estimateStringTokens(text: string): number {
	if (!text) return 0;
	let tokens = 0;
	for (const char of text) {
		const code = char.codePointAt(0) || 0;
		if (code > 0x2e80) {
			tokens += 1.5;
		} else {
			tokens += 0.25;
		}
	}
	return Math.ceil(tokens);
}

export function formatTokenCount(tokens: number): string {
	if (tokens >= 1_000_000) return `${Math.round(tokens / 1_000_000)}M`;
	if (tokens >= 1_000) return `${Math.round(tokens / 1_000)}K`;
	return `${Math.round(tokens)}`;
}
