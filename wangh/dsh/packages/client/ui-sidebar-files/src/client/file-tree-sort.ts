import type { WorkspaceDirectoryEntry } from '@deepseek-ai/dsh-api-workspace-files/types'

/** File-tree ordering, shared by the rendered rows and range selection. */
export interface FileTreeSort {
  key: 'name' | 'time'
  direction: 'asc' | 'desc'
}

export const DEFAULT_FILE_TREE_SORT: FileTreeSort = { key: 'name', direction: 'asc' }
const byName = new Intl.Collator(undefined, { numeric: true, sensitivity: 'base' })

/** A new key starts with names A–Z or newest first; selecting it again reverses it. */
export function nextFileTreeSort(sort: FileTreeSort, key: FileTreeSort['key']): FileTreeSort {
  return { key, direction: sort.key === key
    ? sort.direction === 'asc' ? 'desc' : 'asc'
    : key === 'time' ? 'desc' : 'asc' }
}

/** The displayed upload time, or modification time when there is no upload record. */
export function entryTimestamp(entry: WorkspaceDirectoryEntry): number | undefined {
  const timestamp = entry.uploaded_at ?? entry.modified
  return typeof timestamp === 'number' && Number.isFinite(timestamp) && timestamp >= 0 && timestamp <= 8.64e12
    ? timestamp : undefined
}

/** Sort a copy, keeping folders first and missing times last in either direction. */
export function orderEntries(entries: readonly WorkspaceDirectoryEntry[], sort: FileTreeSort): WorkspaceDirectoryEntry[] {
  const direction = sort.direction === 'asc' ? 1 : -1
  return [...entries].sort((left, right) => {
    const group = Number(right.type === 'directory') - Number(left.type === 'directory')
    if (group !== 0) return group
    if (sort.key === 'time') {
      const a = entryTimestamp(left), b = entryTimestamp(right)
      if (a === undefined && b !== undefined) return 1
      if (b === undefined && a !== undefined) return -1
      if (a !== undefined && b !== undefined && a !== b) return (a - b) * direction
    }
    return (byName.compare(left.name, right.name) || left.name.localeCompare(right.name)) * direction
  })
}
