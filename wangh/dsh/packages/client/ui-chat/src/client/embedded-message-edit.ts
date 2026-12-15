import type { ModelSelectionProjection } from '@deepseek-ai/dsh-agent/types'
import { randomUUID } from '@deepseek-ai/dsh-util-crypto'
/** Reuse WangH's owned message replacement route from the migrated Chat view. */
import type { SessionFace } from '@deepseek-ai/dsh-api-session-controller/client'
import type { SessionSelectSkillsRequest, SessionSelectToolsRequest } from '@deepseek-ai/dsh-api-session-controller/types'
import type { ChatNode } from './contract/chat-nodes.ts'
import { captureEditLanding } from './chat/edit-landing.ts'

interface EmbeddedWindow extends Window {
  __DSH_EMBEDDED__?: boolean
  __DSH_READ_ONLY__?: boolean
  __DSH_BASE_PATH__?: string
  __DSH_SESSION_ID__?: string
  __DSH_EMBED_HOST__?: Window
  __WANGH_WORKSPACE__?: { chatId?: string }
}

/** Editing is an embedded host capability, hidden for inspection and standalone DSH. */
export function canEditEmbeddedMessage(sessionId: SessionFace['sessionId']): boolean {
  const host = window as EmbeddedWindow
  return host.__DSH_EMBEDDED__ === true && host.__DSH_READ_ONLY__ !== true && host.__DSH_SESSION_ID__ === sessionId
}

/** Submit current model and capability choices with durable attachments and apply the returned binding. */
export async function editEmbeddedMessage(session: SessionFace, message: ChatNode<'user'>['data'], failed: string): Promise<void> {
  const host = window as EmbeddedWindow
  if (!canEditEmbeddedMessage(session.sessionId)) throw new Error(failed)
  const basePath = host.__DSH_BASE_PATH__
  if (basePath === undefined || !basePath.startsWith('/') || basePath.startsWith('//')) throw new Error(failed)
  const content = message.content.map(block => {
    if (block.type === 'text' || block.type === 'file' || block.type === 'image') return block
    throw new Error(failed)
  })
  const models = session.projections.faceOf('modelSelection').getSnapshot() as ModelSelectionProjection | undefined
  const selection = models?.next ?? models?.lastUsed
  const enabledTools = session.projections.faceOf('enabledTools').getSnapshot() as Omit<SessionSelectToolsRequest, 'sessionId'> | null | undefined
  const enabledSkills = session.projections.faceOf('enabledSkills').getSnapshot() as Omit<SessionSelectSkillsRequest, 'sessionId'> | null | undefined
  if (host.__DSH_SESSION_ID__ !== session.sessionId || host.__DSH_BASE_PATH__ !== basePath) return
  const response = await fetch(`${basePath}/_wangh/edit`, {
    method: 'POST', credentials: 'same-origin', headers: { Accept: 'application/json', 'Content-Type': 'application/json' },
    body: JSON.stringify({ sessionId: session.sessionId, beforeSeq: message.seq, requestId: randomUUID(),
      clientTimeZone: new Intl.DateTimeFormat().resolvedOptions().timeZone, content,
      ...selection == null ? {} : { selection },
      ...enabledTools == null ? {} : { enabledTools },
      ...enabledSkills == null ? {} : { enabledSkills } }),
  })
  if (!response.ok) throw new Error(failed)
  const envelope = await response.json() as { result?: { ok?: boolean; error?: { message?: string } }; workspace?: { chatId?: string; sessionId?: string; root?: string } }
  if (envelope.result?.ok !== true) throw new Error(envelope.result?.error?.message ?? failed)
  if (host.__DSH_SESSION_ID__ !== session.sessionId || host.__DSH_BASE_PATH__ !== basePath) return
  const workspace = envelope.workspace
  if (workspace?.chatId !== host.__WANGH_WORKSPACE__?.chatId || typeof workspace?.sessionId !== 'string' || typeof workspace.root !== 'string') throw new Error(failed)
  // The replacement view lands the edited row where the pending bubble is now.
  captureEditLanding(workspace.sessionId)
  host.dispatchEvent(new CustomEvent('wangh:dsh:message-edit-rebind', {
    detail: { sourceSessionId: session.sessionId, sessionId: workspace.sessionId },
  }))
  // The outer shell already owns validation and resident iframe retargeting for
  // workspace changes; use that existing event rather than reload the document.
  // `replacesSessionId` lets the host keep this view visible until the replacement renders.
  const parent = host.__DSH_EMBED_HOST__ ?? host.parent
  parent.dispatchEvent(new CustomEvent('wangh:workspace-bound', {
    detail: { ...workspace, replacesSessionId: session.sessionId },
  }))
}
