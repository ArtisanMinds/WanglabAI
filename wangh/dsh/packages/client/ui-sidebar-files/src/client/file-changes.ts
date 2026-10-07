/** Successful file changes from the loaded native Session journal. */
import type { SessionEventLikeEntry } from '@deepseek-ai/dsh-api-session-controller/client'
import type { DiffHunk, WorkspaceEdit } from '@deepseek-ai/dsh-client-ui-primitives'

/** Collect settled mutation metadata on demand; failed writes and transient streams are excluded. */
export function collectFileChanges(entries: readonly SessionEventLikeEntry[]): WorkspaceEdit[] {
  const calls = new Map<string, { name: string; arguments: string }>()
  const changes: WorkspaceEdit[] = []
  for (const { event } of entries) {
    if (event.type === 'tool/call') calls.set(event.data.callId, event.data)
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
      if (call === undefined || !['write', 'edit', 'str_replace_editor', 'apply_patch'].includes(call.name)) continue
      try {
        const args: unknown = JSON.parse(call.arguments)
        if (args !== null && typeof args === 'object') {
          if (call.name === 'str_replace_editor' && 'command' in args && args.command === 'view') continue
          const path = 'file_path' in args ? args.file_path : 'path' in args ? args.path : undefined
          if (typeof path === 'string') changes.push({ id: String(event.seq), time: event.time, path, source: 'tool' })
        }
      } catch (invalidToolArguments) { /* A successful tool with malformed historical arguments has no usable file path. */ }
    }
  }
  return changes.sort((left, right) => right.time - left.time)
}
