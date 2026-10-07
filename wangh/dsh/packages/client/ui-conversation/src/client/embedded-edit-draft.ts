/** Carry the unsent composer document through an owned edit or workspace rebind. */
import type { SessionId } from '@deepseek-ai/dsh-session/types'
import { dshInjectedWorkspaceRoot } from '@deepseek-ai/dsh-client-connection/embed'
import { activeAtToken, formatFileMention } from '@deepseek-ai/dsh-file-reference/grammar'
import { resolveWorkspacePath } from '@deepseek-ai/dsh-util-workspace-path'
import type { DraftSnapshot } from './contract/draft-editor.ts'
import { resolveDraftInput } from './draft.ts'

interface CarriedDraft {
  readonly draft: DraftSnapshot
  readonly files: readonly File[]
}

function workspaceReferences(draft: DraftSnapshot, root: string | undefined): DraftSnapshot {
  if (root === undefined || draft.references.length === 0) return draft
  let cursor = 0
  let text = ''
  const references = draft.references.map(reference => {
    text += draft.text.slice(cursor, reference.offset)
    let mention = reference.ref
    let clipboardText = reference.clipboardText
    if (reference.source === 'reference' && (reference.appearance === 'file' || reference.appearance === 'folder')) {
      const value = mention.startsWith('@"') && mention.endsWith('"') ? mention.slice(0, -1) : mention
      const token = activeAtToken(value, value.length)
      if (token !== undefined) {
        const path = resolveWorkspacePath(root, token.query)
        mention = formatFileMention({
          path: reference.appearance === 'folder' && path.endsWith('/') ? path.slice(0, -1) : path,
          kind: reference.appearance === 'folder' ? 'directory' : 'file',
        }, token.quoted) ?? mention
        clipboardText = mention
      }
    }
    const updated = { ...reference, offset: text.length, ref: mention,
      clipboardText, length: clipboardText.length }
    text += clipboardText
    cursor = reference.offset + reference.length
    return updated
  })
  return resolveDraftInput({ text: text + draft.text.slice(cursor), references })
}

/** Capture before disposal; workspace changes retain file reference origins when the replacement binds. */
export function installEmbeddedEditDraft(options: {
  capture(sessionId: SessionId): CarriedDraft | undefined
  restore(sessionId: SessionId, draft: CarriedDraft): void
}): { restore(sessionId: SessionId): void; dispose(): void } {
  let pending: { sessionId: SessionId; content: CarriedDraft } | undefined
  const receive = (event: Event): void => {
    const detail = (event as CustomEvent<{ sourceSessionId?: unknown; sessionId?: unknown }>).detail
    const host = window as Window & { __DSH_EMBEDDED__?: boolean; __DSH_SESSION_ID__?: string }
    if (host.__DSH_EMBEDDED__ !== true || detail?.sourceSessionId !== host.__DSH_SESSION_ID__
      || typeof detail.sessionId !== 'string' || detail.sessionId === detail.sourceSessionId) return
    if (pending?.sessionId === detail.sessionId) return
    const content = options.capture(detail.sourceSessionId as SessionId)
    if (content !== undefined) pending = { sessionId: detail.sessionId as SessionId,
      content: event.type === 'wangh:dsh:workspace-rebind'
        ? { ...content, draft: workspaceReferences(content.draft, dshInjectedWorkspaceRoot()) }
        : content }
  }
  window.addEventListener('wangh:dsh:message-edit-rebind', receive)
  window.addEventListener('wangh:dsh:workspace-rebind', receive)
  return {
    restore(sessionId) {
      if (pending?.sessionId !== sessionId) return
      const content = pending.content
      // Restoring publishes input state and can synchronously resolve this Session again.
      pending = undefined
      options.restore(sessionId, content)
    },
    dispose() {
      window.removeEventListener('wangh:dsh:message-edit-rebind', receive)
      window.removeEventListener('wangh:dsh:workspace-rebind', receive)
      pending = undefined
    },
  }
}
