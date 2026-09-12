// File-operation listing adapted from DSH-better-sidebar.
// Copyright (c) 2026 dsh-external. MIT; see SIDEBAR_LICENSE.md.
import type { ChatSnapshot, ToolCallBlock } from '@deepseek-ai/dsh-client-runtime/client'
import type { ChatNode } from '../contract/chat-nodes.ts'
import type { WorkspaceFileChange } from '../contract/slots.ts'

/** Read successful native diff results from the loaded conversation, on demand. */
export function collectFileChanges(snapshot: ChatSnapshot): WorkspaceFileChange[] {
  const changes: WorkspaceFileChange[] = []
  const collect = (block: ToolCallBlock, turnSeq: number): void => {
    if ('kind' in block && !block.isError && block.resultView?.card === 'diff') {
      for (const path of new Set(block.resultView.diffs.map(diff => diff.path))) {
        changes.push({ path, time: block.time, target: { turnSeq, callId: block.callId } })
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
