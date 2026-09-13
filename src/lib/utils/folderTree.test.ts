import { describe, expect, it } from 'vitest';
import { folderTree } from './folderTree';

describe('workspace folder hierarchy', () => {
	it('keeps three levels together and treats an unowned parent as the main directory', () => {
		const rows = folderTree([
			{ id: 'leaf', name: 'Notes', parent_id: 'child' },
			{ id: 'root', name: 'Research', parent_id: null },
			{ id: 'child', name: 'Drafts', parent_id: 'root' },
			{ id: 'orphan', name: 'Archive', parent_id: 'other-user' }
		]);
		expect(rows.map((row) => [row.folder.id, row.depth])).toEqual([
			['orphan', 0], ['root', 0], ['child', 1], ['leaf', 2]
		]);
		expect(rows.at(-1)?.path).toEqual(['Research', 'Drafts', 'Notes']);
		expect(rows.at(-1)?.ancestors).toEqual(['root', 'child']);
		expect(rows[1].hasChildren).toBe(true);
	});
});
