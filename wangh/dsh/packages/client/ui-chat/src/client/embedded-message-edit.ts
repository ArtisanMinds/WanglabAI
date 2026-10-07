/** Reuse WangH's owned message replacement route from the migrated Chat view. */
import type { SessionFace } from '@deepseek-ai/dsh-api-session-controller/client'
import type { ChatNode } from './contract/chat-nodes.ts'

interface EmbeddedWindow extends Window {
  __DSH_EMBEDDED__?: boolean
  __DSH_READ_ONLY__?: boolean
  __DSH_BASE_PATH__?: string
  __DSH_SESSION_ID__?: string
  __DSH_EMBED_HOST__?: Window
  __WANGH_WORKSPACE__?: { chatId?: string }
}

/** Editing is an embedded host capability, hidden for inspection and standalone DSH. */
export function canEditEmbeddedMessage(): boolean {
  const host = window as EmbeddedWindow
  return host.__DSH_EMBEDDED__ === true && host.__DSH_READ_ONLY__ !== true
}

function imageBase64(data: Uint8Array): Promise<string> {
  return new Promise((resolve, reject) => {
    const reader = new FileReader()
    reader.onload = () => {
      const url = String(reader.result)
      resolve(url.slice(url.indexOf(',') + 1))
    }
    reader.onerror = () => { reject(reader.error ?? new Error('Image read failed')) }
    reader.readAsDataURL(new Blob([Uint8Array.from(data)]))
  })
}

/** Preserve stored files, read authenticated images, and apply the returned conversation binding. */
export async function editEmbeddedMessage(session: SessionFace, message: ChatNode<'user'>['data'], failed: string): Promise<void> {
  const host = window as EmbeddedWindow
  if (!canEditEmbeddedMessage() || host.__DSH_SESSION_ID__ !== session.sessionId) throw new Error(failed)
  const basePath = host.__DSH_BASE_PATH__
  if (basePath === undefined || !basePath.startsWith('/') || basePath.startsWith('//')) throw new Error(failed)
  const content = await Promise.all(message.content.map(async block => {
    if (block.type === 'text') return block
    if (block.type === 'file') return block
    if (block.type !== 'image') throw new Error(failed)
    const result = await session.readAttachment(block.attachment.attachmentId)
    if (!result.ok) throw new Error(result.error.message)
    return { type: 'image', mediaType: result.value.attachment.mediaType, data: await imageBase64(result.value.data), name: result.value.attachment.name }
  }))
  if (host.__DSH_SESSION_ID__ !== session.sessionId || host.__DSH_BASE_PATH__ !== basePath) return
  const response = await fetch(`${basePath}/_wangh/edit`, {
    method: 'POST', credentials: 'same-origin', headers: { Accept: 'application/json', 'Content-Type': 'application/json' },
    body: JSON.stringify({ sessionId: session.sessionId, beforeSeq: message.seq, requestId: crypto.randomUUID(),
      clientTimeZone: new Intl.DateTimeFormat().resolvedOptions().timeZone, content }),
  })
  if (!response.ok) throw new Error(failed)
  const envelope = await response.json() as { result?: { ok?: boolean; error?: { message?: string } }; workspace?: { chatId?: string; sessionId?: string; root?: string } }
  if (envelope.result?.ok !== true) throw new Error(envelope.result?.error?.message ?? failed)
  if (host.__DSH_SESSION_ID__ !== session.sessionId || host.__DSH_BASE_PATH__ !== basePath) return
  const workspace = envelope.workspace
  if (workspace?.chatId !== host.__WANGH_WORKSPACE__?.chatId || typeof workspace?.sessionId !== 'string' || typeof workspace.root !== 'string') throw new Error(failed)
  host.dispatchEvent(new CustomEvent('wangh:dsh:message-edit-rebind', {
    detail: { sourceSessionId: session.sessionId, sessionId: workspace.sessionId },
  }))
  // The outer shell already owns validation and resident iframe retargeting for
  // workspace changes; use that existing event rather than reload the document.
  const parent = host.__DSH_EMBED_HOST__ ?? host.parent
  parent.dispatchEvent(new CustomEvent('wangh:workspace-bound', { detail: workspace }))
}
