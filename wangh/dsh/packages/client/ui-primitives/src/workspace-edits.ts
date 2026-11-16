/** Successful manual edits retained in the account-scoped browser view, not model context. */
import { structuredPatch } from 'diff'
import { randomUUID } from '@deepseek-ai/dsh-util-crypto'
import type { DiffHunk } from './DiffBlock.tsx'

export interface WorkspaceEdit {
  id: string
  path: string
  time: number
  source?: 'manual' | 'tool'
  diffs?: DiffHunk[]
  /** Present only when this writer knows why it omitted the comparison. */
  previewOmission?: 'size-limit' | 'comparison-limit'
}

const MAX_EDIT_BYTES = 64 * 1024
const MAX_HISTORY_BYTES = 256 * 1024
const encodeSize = (value: unknown): number => new TextEncoder().encode(JSON.stringify(value)).byteLength

/** DSH tool-fs/computeHunkDiffs's three-line contextual fragments, with the DiffBlock edit-search bound. */
function contextualDiffs(path: string, oldText: string, newText: string): DiffHunk[] | undefined {
  if (oldText.length + newText.length > 2_000_000) return undefined
  const patch = structuredPatch('', '', oldText, newText, undefined, undefined,
    { context: 3, maxEditLength: 256, timeout: 25 })
  return patch?.hunks.map(hunk => {
    const oldLines: string[] = [], newLines: string[] = []
    for (const line of hunk.lines) {
      if (line.startsWith('\\')) continue
      const text = line.slice(1)
      if (!line.startsWith('+')) oldLines.push(text)
      if (!line.startsWith('-')) newLines.push(text)
    }
    return { path, oldText: oldLines.length > 0 ? oldLines.join('\n') : null, newText: newLines.join('\n') }
  })
}

/** Read bounded saved comparisons; malformed browser storage is discarded. */
export function readWorkspaceEdits(key: string): WorkspaceEdit[] {
  try {
    const text = localStorage.getItem(key) ?? '[]'
    if (text.length > MAX_HISTORY_BYTES || new TextEncoder().encode(text).byteLength > MAX_HISTORY_BYTES) return []
    const raw: unknown = JSON.parse(text)
    if (!Array.isArray(raw)) return []
    return raw.filter((value): value is WorkspaceEdit => value !== null && typeof value === 'object'
      && typeof value.id === 'string' && typeof value.path === 'string' && typeof value.time === 'number' && Number.isFinite(value.time)
      && (value.source === undefined || value.source === 'manual' || value.source === 'tool')
      && (value.previewOmission === undefined || value.previewOmission === 'size-limit' || value.previewOmission === 'comparison-limit')
      && (value.diffs === undefined || Array.isArray(value.diffs) && value.diffs.every((diff: DiffHunk) => diff !== null
        && typeof diff === 'object' && typeof diff.path === 'string' && (diff.oldText === null || typeof diff.oldText === 'string')
        && typeof diff.newText === 'string'))).slice(0, 20).map(value => ({ ...value, source: value.source ?? 'manual' }))
  } catch (invalidStorage) { return [] }
}
/** Record only a successful save; bound each comparison to 64 KiB and the latest 20 records to 256 KiB. */
export function rememberWorkspaceEdit(key: string, path: string, oldText: string, newText: string): void {
  if (oldText === newText) return
  const entry: WorkspaceEdit = { id: randomUUID(), path, time: Date.now(), source: 'manual', diffs: [{ path, oldText, newText }] }
  if (oldText.length + newText.length > MAX_EDIT_BYTES || encodeSize(entry) > MAX_EDIT_BYTES) {
    const diffs = contextualDiffs(path, oldText, newText)
    if (diffs === undefined) {
      delete entry.diffs
      entry.previewOmission = 'comparison-limit'
    } else {
      entry.diffs = diffs
      if (encodeSize(entry) > MAX_EDIT_BYTES) {
        delete entry.diffs
        entry.previewOmission = 'size-limit'
      }
    }
  }
  const edits = [entry, ...readWorkspaceEdits(key)].slice(0, 20)
  while (edits.length > 0 && encodeSize(edits) > MAX_HISTORY_BYTES) edits.pop()
  try { localStorage.setItem(key, JSON.stringify(edits)) } catch (storageUnavailable) { /* Saving the file succeeded even if the browser cannot retain its comparison. */ }
}
