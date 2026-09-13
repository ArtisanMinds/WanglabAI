const filterPrefixes = ['tag:', 'folder:', 'pinned:', 'archived:', 'shared:'];

export function highlightSearchText(text: string, query: string) {
	const terms = [...new Set(query.trim().split(/\s+/).filter(
		word => word && !filterPrefixes.some(prefix => word.toLowerCase().startsWith(prefix))
	))].sort((a, b) => b.length - a.length);
	if (!terms.length) return [{ text, highlight: false }];
	const pattern = new RegExp(terms.map(term => term.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')).join('|'), 'gi');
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
