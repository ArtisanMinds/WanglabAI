import { expect, it } from 'vitest'
import { changePathLabel, normalizedChangePath } from '../src/client/file-change-paths.ts'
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
  const state: FilesTabState = { root: '/work', expanded: [], scrollTop: 0, autoRefresh: true,
    levels: { '/work': { kind: 'ready', level: { truncated: false, entries: [{ type: 'directory',
      name: 'Previous conversation', path: '.folder-files/.conversation-files/id', absolute_path: '/storage/.folder/uuid', shared: true }] } } } }
  const label = changePathLabel(state, 'Shared files')
  expect(label('/work/.folder-files/.conversation-files/id/report.md')).toBe('Previous conversation/report.md')
  expect(label('/storage/.folder/uuid/report.md')).toBe('Previous conversation/report.md')
  expect(label('/work/.folder-files/.conversation-files/unknown/report.md')).toBe('Shared files/report.md')
  expect(label('/work/src/report.md')).toBe('src/report.md')
  expect(label('/work/.folders/00000000-1111-4222-8333-444444444444/摘要_修订稿.md')).toBe('Shared files/摘要_修订稿.md')
})
