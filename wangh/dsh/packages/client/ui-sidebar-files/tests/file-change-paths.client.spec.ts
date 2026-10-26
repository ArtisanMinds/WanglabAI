import { expect, it } from 'vitest'
import { fileChangePaths, normalizedChangePath } from '../src/client/file-change-paths.ts'
import type { FilesTabState } from '../src/client/store.ts'

it.each([
  ['/work', './src/../report.md', '/work/report.md'],
  ['/work', '/work/report.md', '/work/report.md'],
  ['C:\\work', '.\\src\\..\\report.md', 'C:/work/report.md'],
  ['C:\\work', 'D:\\shared\\report.md', 'D:/shared/report.md'],
  ['\\\\server\\share', 'src/../report.md', '//server/share/report.md'],
  ['/', './report.md', '/report.md'],
])('resolves portable file identity for %s and %s', (root, path, expected) => {
  expect(normalizedChangePath(root, path)).toBe(expected)
})

it('uses existing shared-directory labels for virtual and original paths and a generic label when uncached', () => {
  const state: FilesTabState = { root: '/work', expanded: [], scrollTop: 0, autoRefresh: true, sort: { key: 'name', direction: 'asc' },
    levels: { '/work': { kind: 'ready', level: { truncated: false, entries: [{ type: 'directory',
      name: 'Previous conversation', path: '.folder-files/.conversation-files/id', absolute_path: '/storage/.folder/uuid', shared: true }] } } } }
  const label = fileChangePaths(state, 'Shared files').labelFor
  expect(label('/work/.folder-files/.conversation-files/id/report.md')).toBe('Previous conversation/report.md')
  expect(label('/storage/.folder/uuid/report.md')).toBe('Previous conversation/report.md')
  expect(label('/work/.folder-files/.conversation-files/unknown/report.md')).toBe('Shared files/report.md')
  expect(label('/work/src/report.md')).toBe('src/report.md')
  expect(label('/work/.folders/00000000-1111-4222-8333-444444444444/摘要_修订稿.md')).toBe('Shared files/摘要_修订稿.md')
})

const nativeRoot = '/home/user/workspace/.wangh/chats/0123456789abcdef'
const folderRoot = '/home/user/workspace/.folders/00000000-1111-4222-8333-444444444444'
const workspace = { root: nativeRoot, label: 'patent', folderId: 'folder', folderRoot, scope: 'chat-folder' }
const state: FilesTabState = { root: nativeRoot, expanded: [], scrollTop: 0, autoRefresh: true, sort: { key: 'name', direction: 'asc' }, levels: {
  [nativeRoot]: { kind: 'ready', level: { truncated: false, entries: [
    { name: 'report.md', type: 'file', path: '.folder-files/report.md', absolute_path: `${folderRoot}/report.md` },
    { name: 'Earlier conversation', type: 'directory', path: '.folder-files/.conversation-files/chat-id', absolute_path: '/private/source' },
    { name: 'external.md', type: 'file', path: '/another/folder/external.md', absolute_path: '/another/folder/external.md' },
  ] } },
  [`${nativeRoot}/.folder-files/.conversation-files/chat-id`]: { kind: 'ready', level: { truncated: false, entries: [
    { name: 'report.md', type: 'file', path: '.folder-files/.conversation-files/chat-id/report.md', absolute_path: '/private/source/report.md' },
  ] } },
} }

it('uses the confirmed current folder and source aliases across a different native cwd', () => {
  const paths = fileChangePaths(state, 'Shared files', { embedded: true, workspace, rootLabel: 'patent' })
  expect(paths.labelFor(`${folderRoot}/report.md`)).toBe('patent/report.md')
  expect(paths.labelFor(`${nativeRoot}/.folder-files/report.md`)).toBe('patent/report.md')
  expect(paths.labelFor('/private/source/report.md')).toBe('patent/Earlier conversation/report.md')
  expect(paths.choices()).toEqual([
    { path: `${folderRoot}/report.md`, label: 'report.md' },
    { path: '/private/source/report.md', label: 'Earlier conversation/report.md' },
  ])
  expect(JSON.stringify(paths.choices().map(file => file.label))).not.toMatch(/home\/user|\.folders|\.wangh|chat-id|00000000/u)
  expect(paths.labelFor('/outside/private/report.md')).toBe('Shared files/report.md')
})

it('only adds an unloaded current history target whose current-scope membership is confirmed', () => {
  const paths = fileChangePaths(state, 'Shared files', { embedded: true, workspace, rootLabel: 'patent' })
  expect(paths.choices(`${folderRoot}/not-loaded/revision.md`)[0]).toEqual({
    path: `${folderRoot}/not-loaded/revision.md`, label: 'not-loaded/revision.md',
  })
  expect(paths.choices('/private/source/not-loaded.md')[0]?.label).toBe('Earlier conversation/not-loaded.md')
  for (const path of [`${nativeRoot}/report.md`, '/another/folder/report.md', `${folderRoot}-other/report.md`,
    `${nativeRoot}/.folder-files/.conversation-files/unknown-id/report.md`, `${folderRoot}/../other/report.md`]) {
    expect(paths.choices(path)).toEqual(paths.choices())
  }
  // No basename matching between the current folder and unrelated storage.
  expect(paths.choices('/another/folder/report.md').map(file => file.path)).not.toContain('/another/folder/report.md')
})

it('deduplicates known aliases and keeps folder-relative choices stable when the folder is renamed', () => {
  const path = `${nativeRoot}/.folder-files/./report.md`
  const paths = fileChangePaths(state, 'Shared files', { embedded: true, workspace, rootLabel: 'patent' })
  expect(paths.choices(path)).toHaveLength(2)
  expect(paths.choices(path)[0]?.path).toBe(path)
  const renamed = fileChangePaths(state, 'Shared files', { embedded: true,
    workspace: { ...workspace, label: 'Renamed' }, rootLabel: 'Renamed' })
  expect(renamed.choices().map(file => file.label)).toEqual(['report.md', 'Earlier conversation/report.md'])
})

it('does not infer a missing folder root from the native cwd or a matching basename', () => {
  const paths = fileChangePaths({ ...state, levels: {} }, 'Shared files', { embedded: true,
    workspace: { ...workspace, folderRoot: null }, rootLabel: 'patent' })
  expect(paths.choices(`${folderRoot}/report.md`)).toEqual([])
  expect(paths.choices(`${nativeRoot}/report.md`)).toEqual([])
  expect(paths.choices(`${nativeRoot}/.folder-files/report.md`)).toEqual([
    { path: `${nativeRoot}/.folder-files/report.md`, label: 'report.md' },
  ])
})

it('omits only the selected folder title and retains a real child directory with the same name', () => {
  const paths = fileChangePaths({ ...state, levels: {} }, 'Shared files', { embedded: true, workspace, rootLabel: 'patent' })
  expect(paths.choices(`${folderRoot}/patent/report.md`)).toEqual([
    { path: `${folderRoot}/patent/report.md`, label: 'patent/report.md' },
  ])
  expect(paths.labelFor('/unknown/report.md')).toBe('Shared files/report.md')
  expect(paths.choices('/unknown/report.md')).toEqual([])
})

it('excludes an old named-folder cwd after the current selection becomes private', () => {
  const root = '/home/user/workspace/.folders/old-folder'
  const currentRoot = '/home/user/workspace/.wangh/chats/current-private-chat'
  const state: FilesTabState = { root, levels: { [root]: { kind: 'ready', level: { truncated: false, entries: [
    { name: 'report.md', type: 'file', path: '.folder-files/report.md', absolute_path: `${currentRoot}/report.md` },
    { name: 'drafts', type: 'directory', path: '.folder-files/drafts', absolute_path: `${currentRoot}/drafts` },
  ] } } }, expanded: [], scrollTop: 0, autoRefresh: true, sort: { key: 'name', direction: 'asc' } }
  const paths = fileChangePaths(state, 'Shared files', { embedded: true, rootLabel: 'Default workspace',
    workspace: { root, label: null, folderId: null, folderRoot: null, scope: 'private' } })
  expect(paths.choices(`${root}/report.md`)).toEqual([
    { path: `${currentRoot}/report.md`, label: 'report.md' },
  ])
  expect(paths.choices(`${currentRoot}/drafts/not-loaded.md`)[0]).toEqual({
    path: `${currentRoot}/drafts/not-loaded.md`, label: 'drafts/not-loaded.md',
  })
  expect(paths.labelFor(`${root}/report.md`)).toBe('Shared files/report.md')
})
