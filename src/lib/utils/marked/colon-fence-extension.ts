/**
 * Marked extension for colon-fence blocks (:::type ... :::).
 *
 * Newer model outputs can use these fences for semantically distinct content
 * such as writing drafts, code execution output, or search results.
 */

function colonFenceTokenizer(this: any, src: string) {
	const match = /^:::([\w-]+)[^\n]*\n([\s\S]*?)(?:\n:::(?:\s*(?:\n|$)))/.exec(src);
	if (match) {
		const fenceType = match[1];
		const text = match[2].trim();
		const raw = match[0];

		const tokens: any[] = [];
		this.lexer.blockTokens(text, tokens);

		return {
			type: 'colonFence',
			raw,
			fenceType,
			text,
			tokens
		};
	}
}

function colonFenceStart(src: string) {
	const idx = src.match(/^:::\w/m);
	return idx ? idx.index! : -1;
}

function colonFenceRenderer(token: any) {
	return `<div class="colon-fence colon-fence-${token.fenceType}">${token.text}</div>`;
}

function colonFenceExtension() {
	return {
		name: 'colonFence',
		level: 'block' as const,
		start: colonFenceStart,
		tokenizer: colonFenceTokenizer,
		renderer: colonFenceRenderer
	};
}

export default function (options = {}) {
	return {
		extensions: [colonFenceExtension()]
	};
}
