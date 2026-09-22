// File-operation listing adapted from DSH-better-sidebar.
// Copyright (c) 2026 dsh-external. MIT; see SIDEBAR_LICENSE.md.
import type { ChatSnapshot, ConversationSnapshot, ToolCallBlock } from '@deepseek-ai/dsh-client-runtime/client'
import type { ChatNode } from '../contract/chat-nodes.ts'
import type { WorkspaceFileChange, WorkspaceManualFileChange } from '../contract/slots.ts'

/**
 * Retain recent local comparisons separately from keystroke-persisted drafts.
 * @param previous - earlier successful saves in this browser session scope.
 * @param path - edited workspace file path.
 * @param oldText - editor baseline before the save.
 * @param newText - successfully saved text.
 * @returns at most 20 comparisons within a 256 KiB serialized UTF-8 budget.
 */
export function rememberManualFileChange(
  previous: readonly WorkspaceManualFileChange[], path: string, oldText: string, newText: string,
): readonly WorkspaceManualFileChange[] {
  if (oldText === newText) return previous
  const encoder = new TextEncoder()
  const size = (value: unknown): number => encoder.encode(JSON.stringify(value)).byteLength
  const edit: WorkspaceManualFileChange = {
    id: crypto.randomUUID(), path, time: Date.now(),
    diff: oldText.length + newText.length <= 64 * 1024 ? { oldText, newText } : null,
  }
  if (size(edit) > 64 * 1024) edit.diff = null
  const result = [edit, ...previous.slice(0, 19)]
  let bytes = size(result)
  while (bytes > 256 * 1024 && result.length > 1) {
    const removed = result.pop()!
    bytes -= size(removed) + 1
  }
  return result
}

/** Read successful native diffs and write/edit results from the loaded conversation. */
export function collectFileChanges(snapshot: ChatSnapshot): WorkspaceFileChange[] {
  const changes: WorkspaceFileChange[] = []
  const collect = (block: ToolCallBlock, turnSeq: number): void => {
    if ('kind' in block && !block.isError) {
      const paths = block.resultView?.card === 'diff'
        ? block.resultView.diffs.map(diff => diff.path)
        : changedPaths(block.call)
      for (const path of new Set(paths)) {
        const diffs = block.resultView?.card === 'diff'
          ? block.resultView.diffs.filter(diff => diff.path === path) : undefined
        changes.push({ path, time: block.time, target: { turnSeq, callId: block.callId },
          ...(diffs === undefined ? {} : { diffs }) })
      }
    }
    for (const child of block.subCalls) collect(child, turnSeq)
  }
  for (const value of snapshot.nodes.values()) {
    if (value.kind !== 'tool-call') continue
    const node = value as ChatNode<'tool-call'>
    const turnSeq = node.location.kind === 'step' || node.location.kind === 'turn'
      ? node.location.turn.start?.seq ?? node.anchorSeq : node.anchorSeq
    collect(node.data.root, turnSeq)
  }
  return changes.sort((a, b) => b.time - a.time)
}

/** Last settled file write, including writes nested in code dispatch. */
export function fileChangeVersion(nodes: ConversationSnapshot['chat']['legacy']['nodes']): number {
  const changed = (block: ToolCallBlock): boolean => {
    if ('kind' in block && !block.isError
      && (block.resultView?.card === 'diff' && block.resultView.diffs.length > 0
        || changedPaths(block.call).length > 0)) return true
    return block.subCalls.some(changed)
  }
  for (let index = nodes.length - 1; index >= 0; index -= 1) {
    const node = nodes[index]
    if (node?.kind === 'tool-result' && changed(node)) return node.seq
  }
  return 0
}

// DSH-better-sidebar's fallback: successful write/edit calls with model-provided paths.
const WRITE_TOOLS = new Set(['write', 'create', 'edit', 'str_replace', 'str-replace-editor', 'multi-edit'])
function changedPaths(call: { name: string; argsRaw: string } | null): string[] {
  if (call === null || !WRITE_TOOLS.has(call.name)) return []
  let parsed: unknown
  try { parsed = JSON.parse(call.argsRaw) } catch { return [] }
  if (parsed === null || typeof parsed !== 'object' || Array.isArray(parsed)) return []
  const args = parsed as Record<string, unknown>
  for (const key of ['file_path', 'path', 'filePath']) {
    const value = args[key]
    if (typeof value === 'string' && value.length > 0) return [value]
  }
  return []
}
