import { describe, expect, it } from 'vitest';
import { folderTree, sidebarFolderRows } from './folderTree';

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

describe('sidebar folder rows', () => {
	const folders = [
		{ id: 'course', name: 'Course', chat_count: 0 },
		{ id: 'week', name: 'Week 3', parent_id: 'course', chat_count: 2 },
		{ id: 'notes', name: 'Notes', parent_id: 'week', chat_count: 0 },
		{ id: 'empty', name: 'Empty' },
		{ id: 'fresh', name: 'Fresh', chat_count: 0 }
	];
	it('lists every top-level folder and nested folders with conversations, flat, by full path', () => {
		expect(sidebarFolderRows(folders, new Set()).map(row => row.label)).toEqual(['Course', 'Course / Week 3', 'Empty', 'Fresh']);
	});
	it('keeps a new, selected or current nested folder visible while it is empty', () => {
		expect(sidebarFolderRows(folders, new Set(['notes'])).map(row => row.label)).toContain('Course / Week 3 / Notes');
	});
});

it('keeps the managed Library root first in the conversation picker and sidebar', () => {
	const roots = [{id:'a',name:'Art'}, {id:'renamed',name:'Reading',meta:{system:'library'}}, {id:'ordinary',name:'Library'}];
	expect(folderTree(roots).map(row => row.folder.id)).toEqual(['renamed','a','ordinary']);
	expect(sidebarFolderRows(roots, new Set()).map(row => row.id)).toEqual(['renamed','a','ordinary']);
});
