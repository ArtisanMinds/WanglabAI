export type FolderNode = { id: string; name: string; parent_id?: string | null; meta?: { system?: string } | null };

export function folderTree<T extends FolderNode>(folders: readonly T[], locale?: string) {
	const byId = new Map(folders.map((folder) => [folder.id, folder]));
	const children = new Map<string | null, T[]>();
	const collator = new Intl.Collator(locale, { numeric: true, sensitivity: 'base' });
	for (const folder of folders) {
		const parent = folder.parent_id && byId.has(folder.parent_id) ? folder.parent_id : null;
		const siblings = children.get(parent) ?? [];
		siblings.push(folder);
		children.set(parent, siblings);
	}
	for (const [parent, siblings] of children) {
		siblings.sort((a, b) => (parent === null ? Number(b.meta?.system === 'library') - Number(a.meta?.system === 'library') : 0)
			|| collator.compare(a.name, b.name));
	}
	const rows: { folder: T; ancestors: string[]; path: string[]; depth: number; hasChildren: boolean }[] = [];
	const visited = new Set<string>();
	function visit(folder: T, ancestors: string[], path: string[]) {
		if (visited.has(folder.id)) return;
		visited.add(folder.id);
		const names = [...path, folder.name];
		rows.push({ folder, ancestors, path: names, depth: ancestors.length, hasChildren: children.has(folder.id) });
		for (const child of children.get(folder.id) ?? []) visit(child, [...ancestors, folder.id], names);
	}
	for (const root of children.get(null) ?? []) visit(root, [], []);
	return rows;
}

/**
 * Sidebar rows, flat and labelled by full path: every top-level folder the user
 * created, plus nested folders that hold conversations. `keep` names nested
 * folders that must stay visible anyway (a new folder, the open chat's folder,
 * the selected folder). Empty nested folders remain reachable from the
 * conversation's workspace picker, which lists every folder.
 */
export function sidebarFolderRows<T extends FolderNode & { chat_count?: number }>(
	folders: readonly T[], keep: ReadonlySet<string>, locale?: string
) {
	return folderTree(folders, locale)
		.filter(({ folder, depth }) => depth === 0 || (folder.chat_count ?? 0) > 0 || keep.has(folder.id))
		.map(({ folder, path }) => ({ id: folder.id, label: path.join(' / ') }));
}
