/** Successful file changes from the loaded native Session journal. */
import type { SessionEventLikeEntry } from '@deepseek-ai/dsh-api-session-controller/client'
import type {} from '@deepseek-ai/dsh-tool-registry-ptc/types'
import type { DiffHunk, WorkspaceEdit } from '@deepseek-ai/dsh-client-ui-primitives/client'

/**
 * Read a mutation target from logged tool arguments, including parsed PTC arguments.
 * @param name - dispatched tool name.
 * @param value - decoded arguments.
 * @returns the changed path, or absence for reads and unsupported tools.
 */
export function mutationPath(name: string, value: unknown): string | undefined {
  if (!['write', 'edit', 'str_replace_editor', 'apply_patch'].includes(name)
    || value === null || typeof value !== 'object') return undefined
  if (name === 'str_replace_editor' && 'command' in value && value.command === 'view') return undefined
  const path = 'file_path' in value ? value.file_path : 'path' in value ? value.path : undefined
  return typeof path === 'string' ? path : undefined
}

/**
 * Collect settled mutation metadata on demand; failed writes and transient streams are excluded.
 * @param entries - currently loaded Session journal.
 * @returns successful direct and PTC file operations, newest first.
 */
export function collectFileChanges(entries: readonly SessionEventLikeEntry[]): WorkspaceEdit[] {
  const calls = new Map<string, { name: string; arguments: string }>()
  const changes: WorkspaceEdit[] = []
  for (const { event } of entries) {
    if (event.type === 'tool/call') calls.set(event.data.callId, event.data)
    if (event.type === 'tool/ptc-dispatch' && !event.data.isError) {
      const path = mutationPath(event.data.name, event.data.arguments)
      if (path !== undefined) changes.push({ id: String(event.seq), time: event.time, path, source: 'tool' })
    }
    if (event.type !== 'tool/result' || event.surfaceOp !== 'append' || event.data.message.isError === true) continue
    const meta = event.data.meta !== null && typeof event.data.meta === 'object' && !Array.isArray(event.data.meta)
      ? event.data.meta : undefined
    const raw = meta?.diffs
    if (Array.isArray(raw) && raw.length === 0 && meta?.operation === 'update') continue
    const diffs: DiffHunk[] = []
    if (Array.isArray(raw)) for (const value of raw) {
      if (value !== null && typeof value === 'object' && !Array.isArray(value) && typeof value.path === 'string'
        && (value.oldText === null || typeof value.oldText === 'string') && typeof value.newText === 'string') diffs.push({ path: value.path, oldText: value.oldText, newText: value.newText })
    }
    if (diffs.length > 0) {
      for (const path of new Set(diffs.map(diff => diff.path))) changes.push({ id: `${event.seq}:${path}`, time: event.time, path, source: 'tool', diffs: diffs.filter(diff => diff.path === path) })
    } else {
      const call = calls.get(event.data.message.source.callId)
      if (call === undefined) continue
      try {
        const args: unknown = JSON.parse(call.arguments)
        const path = mutationPath(call.name, args)
        if (path !== undefined) changes.push({ id: String(event.seq), time: event.time, path, source: 'tool' })
      } catch (_invalidToolArguments) { /* A successful tool with malformed historical arguments has no usable file path. */ }
    }
  }
  return changes.sort((left, right) => right.time - left.time)
}
