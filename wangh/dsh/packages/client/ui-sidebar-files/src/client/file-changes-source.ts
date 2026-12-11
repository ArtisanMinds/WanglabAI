/** Lazy journal projection for the open file-changes view. */
import type {} from '@deepseek-ai/dsh-tool-registry-ptc/types'
import type { SessionEventLikeEntry, SessionEventSource } from '@deepseek-ai/dsh-api-session-controller/client'
import type { WorkspaceEdit } from '@deepseek-ai/dsh-client-ui-primitives/client'
import type { ObservableSnapshot } from '@deepseek-ai/dsh-client-store'
import { collectFileChanges, mutationPath } from './file-changes.ts'

interface FileChangesSource extends ObservableSnapshot<WorkspaceEdit[]> {
  /** @returns refreshed loaded-window and manual records. */
  refresh: () => WorkspaceEdit[]
}

/**
 * Observe settled file operations only while the changes view has readers.
 * @param journal - current Session event source.
 * @param manual - account-scoped manual edit reader.
 * @param observeManual - browser storage invalidations for these records.
 * @param enabled - whether the captured account still owns this view.
 * @returns a stable framework-hook source and explicit reload action.
 */
export function createFileChangesSource(
  journal: () => SessionEventSource | undefined,
  manual: () => WorkspaceEdit[],
  observeManual: (changed: () => void) => () => void,
  enabled: () => boolean,
): FileChangesSource {
  const listeners = new Set<() => void>()
  const mutationCalls = new Set<string>()
  let snapshot: WorkspaceEdit[] | undefined
  let stop: (() => void) | undefined
  let revision = -1
  const rememberCalls = (entries: readonly SessionEventLikeEntry[]): void => {
    for (const { event } of entries) if (event.type === 'tool/call'
      && ['write', 'edit', 'str_replace_editor', 'apply_patch'].includes(event.data.name)) mutationCalls.add(event.data.callId)
  }
  const refresh = (): WorkspaceEdit[] => {
    const window = journal()?.getSnapshot()
    const entries = window?.entries ?? []
    revision = window?.revision ?? -1
    mutationCalls.clear()
    rememberCalls(entries)
    snapshot = enabled() ? [...collectFileChanges(entries), ...manual()].sort((a, b) => b.time - a.time) : []
    for (const listener of listeners) listener()
    return snapshot
  }
  const changed = (): void => {
    const window = journal()?.getSnapshot()
    if (window === undefined || window.revision === revision) return
    const previousRevision = revision
    revision = window.revision
    const change = window.change
    if (change.kind === 'settle-assistant') return
    rememberCalls(change.entries)
    const relevant = change.entries.some(({ event }) => {
      if (event.type === 'tool/ptc-dispatch') return !event.data.isError && mutationPath(event.data.name, event.data.arguments) !== undefined
      if (event.type !== 'tool/result' || event.surfaceOp !== 'append' || event.data.message.isError === true) return false
      return mutationCalls.has(event.data.message.source.callId)
        || event.data.meta !== null && typeof event.data.meta === 'object' && 'diffs' in event.data.meta
    })
    // A replacement can remove old records; prepended calls can complete a retained result.
    if (relevant || change.kind === 'replace' || change.kind === 'prepend'
      && change.entries.some(({ event }) => event.type === 'tool/call' || event.type === 'tool/result')
      || window.revision !== previousRevision + 1) refresh()
  }
  return {
    getSnapshot: (): WorkspaceEdit[] => snapshot ?? refresh(),
    subscribe(listener: () => void): () => void {
      listeners.add(listener)
      if (listeners.size === 1) {
        const unjournal = journal()?.subscribe(changed)
        const unmanual = observeManual(() => { refresh() })
        stop = () => { unjournal?.(); unmanual() }
        changed()
      }
      return () => {
        listeners.delete(listener)
        if (listeners.size === 0) { stop?.(); stop = undefined; snapshot = undefined; mutationCalls.clear(); revision = -1 }
      }
    },
    refresh,
  }
}
