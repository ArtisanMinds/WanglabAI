import { Lexer, type Token } from 'marked';

// Use Open WebUI's installed Markdown lexer for short snippets. Search rows
// remain plain text instead of mounting another rich-message renderer.
export const snippetText = (tokens: Token[]): string => tokens.map(token => {
	if (token.type === 'list') return snippetText(token.items) + ' ';
	if (token.type === 'table') {
		return [token.header, ...token.rows].flat().map(cell => snippetText(cell.tokens)).join(' ') + ' ';
	}
	if (token.type === 'space' || token.type === 'br' || token.type === 'hr') return ' ';
	if ('tokens' in token && token.tokens) {
		return snippetText(token.tokens) + (['paragraph', 'heading', 'blockquote', 'list_item'].includes(token.type) ? ' ' : '');
	}
	return ('text' in token ? token.text : token.raw) + (token.type === 'code' ? ' ' : '');
}).join('');

const filterPrefixes = ['tag:', 'folder:', 'pinned:', 'archived:', 'shared:'];

const searchPattern = (query: string) => {
	const terms = [...new Set(query.trim().split(/\s+/).filter(
		word => word && !filterPrefixes.some(prefix => word.toLowerCase().startsWith(prefix))
	))].sort((a, b) => b.length - a.length);
	return terms.length
		? new RegExp(terms.map(term => term.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')).join('|'), 'gi')
		: null;
};

/** Keep the matching passage visible in the compact search-result row. */
export function getSearchSnippet(text: string, query: string): string {
	const content = snippetText(Lexer.lex(text)).replace(/\s+/g, ' ').trim();
	const match = searchPattern(query)?.exec(content);
	const start = Math.max(0, (match?.index ?? 0) - 24);
	const end = Math.min(content.length, Math.max(start + 160, (match?.index ?? 0) + (match?.[0].length ?? 0)));
	return `${start > 0 ? '…' : ''}${content.slice(start, end)}${end < content.length ? '…' : ''}`;
}

export function highlightSearchText(text: string, query: string) {
	const pattern = searchPattern(query);
	if (!pattern) return [{ text, highlight: false }];
	const parts: { text: string; highlight: boolean }[] = [];
	let position = 0;
	for (const match of text.matchAll(pattern)) {
		const index = match.index!;
		if (index > position) parts.push({ text: text.slice(position, index), highlight: false });
		parts.push({ text: match[0], highlight: true });
		position = index + match[0].length;
	}
	if (position < text.length) parts.push({ text: text.slice(position), highlight: false });
	return parts;
}

export function mergeSearchResults<T extends { id: string }>(existing: T[], incoming: T[]): T[] {
	const rows = new Map(existing.map(row => [row.id, row]));
	for (const row of incoming) rows.set(row.id, row);
	return [...rows.values()];
}
