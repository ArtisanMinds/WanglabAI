import { describe, expect, it } from 'vitest'
import type { WorkspaceDirectoryEntry } from '@deepseek-ai/dsh-api-workspace-files/types'
import { orderEntries } from '../src/client/file-tree-sort.ts'

describe('file-tree time ordering', () => {
  const entries: readonly WorkspaceDirectoryEntry[] = Object.freeze([
    { name: 'file10.md', type: 'file', modified: 200 },
    { name: 'folder', type: 'directory', modified: 10 },
    { name: 'file2.md', type: 'file', uploaded_at: 200, modified: 999 },
    { name: 'older.md', type: 'file', modified: 100 },
    { name: 'missing.md', type: 'file' },
    { name: 'invalid.md', type: 'file', modified: NaN },
    { name: 'oversized.md', type: 'file', modified: Infinity },
    { name: 'negative.md', type: 'file', modified: -1 },
  ])

  it.each([
    ['asc', ['folder', 'older.md', 'file2.md', 'file10.md', 'invalid.md', 'missing.md', 'negative.md', 'oversized.md']],
    ['desc', ['folder', 'file10.md', 'file2.md', 'older.md', 'oversized.md', 'negative.md', 'missing.md', 'invalid.md']],
  ] as const)('sorts %s by the displayed timestamp, with unknown times last and natural name ties', (direction, expected) => {
    expect(orderEntries(entries, { key: 'time', direction }).map(entry => entry.name)).toEqual(expected)
    expect(entries[0]?.name).toBe('file10.md')
  })

  it('keeps directories first when reversing name order', () => {
    expect(orderEntries(entries.slice(0, 4), { key: 'name', direction: 'desc' }).map(entry => entry.name))
      .toEqual(['folder', 'older.md', 'file10.md', 'file2.md'])
  })

  it('handles empty listings, single entries, and a valid epoch without special list branches', () => {
    expect(orderEntries([], { key: 'time', direction: 'desc' })).toEqual([])
    const epoch: WorkspaceDirectoryEntry = { name: 'epoch', type: 'file', modified: 0 }
    expect(orderEntries([epoch], { key: 'time', direction: 'desc' })).toEqual([epoch])
    expect(orderEntries([{ name: 'unknown', type: 'file' }, epoch], { key: 'time', direction: 'asc' })).toEqual([
      epoch, { name: 'unknown', type: 'file' },
    ])
  })
})
