import type { WorkspaceOperations } from './workspace-ops.ts'

export interface WorkspaceTrashEntry {
  path: string
  name: string
  shared?: boolean
  directory: boolean
}

export interface WorkspaceTrashResult {
  entry: WorkspaceTrashEntry
  ok: boolean
  /** Recycle-bin id of a successful move, used to undo it. */
  trashId?: string
  error?: unknown
}

/** Move selected entries to the existing recycle-bin route with bounded requests. */
export async function trashWorkspaceEntries(
  entries: readonly WorkspaceTrashEntry[], operations: Pick<WorkspaceOperations, 'change'>, signal: AbortSignal, concurrency = 3,
): Promise<WorkspaceTrashResult[]> {
  const results: WorkspaceTrashResult[] = new Array(entries.length)
  let next = 0
  const worker = async (): Promise<void> => {
    while (!signal.aborted) {
      const index = next++
      if (index >= entries.length) return
      const entry = entries[index]!
      try {
        const trashId = await operations.change(entry.path, 'trash', '', signal)
        if (signal.aborted) return
        results[index] = trashId === undefined ? { entry, ok: true } : { entry, ok: true, trashId }
      } catch (error) {
        if (signal.aborted) return
        results[index] = { entry, ok: false, error }
      }
    }
  }
  await Promise.all(Array.from({ length: Math.max(1, Math.min(entries.length, Math.floor(concurrency) || 1)) }, worker))
  return results.filter((result): result is WorkspaceTrashResult => result !== undefined)
}
