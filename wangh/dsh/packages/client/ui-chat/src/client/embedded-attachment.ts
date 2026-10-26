import type { FileAttachmentRef } from '@deepseek-ai/dsh-attachment'

interface EmbeddedWindow extends Window {
  __DSH_BASE_PATH__?: string
  __DSH_SESSION_ID__?: string
  __DSH_EMBED_HOST__?: Window
}

/** Open the upload's current workspace file, falling back to its retained original. */
export async function openEmbeddedAttachment(
  sessionId: string, attachment: FileAttachmentRef, openFile: (path: string) => Promise<void>,
): Promise<void> {
  const host = window as EmbeddedWindow
  const basePath = host.__DSH_BASE_PATH__
  const current = () => host.__DSH_SESSION_ID__ === sessionId && host.__DSH_BASE_PATH__ === basePath
  if (!current()) return
  const parent = host.__DSH_EMBED_HOST__ ?? host.parent
  const fallback = (id?: string) => {
    if (current()) parent.postMessage({ type: 'wangh:dsh:file-preview', ...(id === undefined
      ? { attachment } : { src: `/api/v1/files/${encodeURIComponent(id)}/content` }) }, host.location.origin)
  }
  if (basePath === undefined || !basePath.startsWith('/') || basePath.startsWith('//')) { fallback(); return }
  const controller = new AbortController()
  const timeout = setTimeout(() => { controller.abort() }, 10_000)
  let resolved: { id: string; path: string | null } | undefined
  try {
    const response = await fetch(`${basePath}/_wangh/attachments/resolve`, {
      method: 'POST', credentials: 'same-origin', signal: controller.signal,
      headers: { Accept: 'application/json', 'Content-Type': 'application/json' },
      body: JSON.stringify({ ...attachment, sessionId }),
    })
    if (!current() || response.status === 409) return
    if (response.ok) {
      const value: unknown = await response.json()
      if (typeof value === 'object' && value !== null && 'id' in value && 'path' in value
        && typeof value.id === 'string' && /^[a-zA-Z0-9_-]+$/.test(value.id)
        && (value.path === null || (typeof value.path === 'string' && value.path.length > 0))) {
        resolved = { id: value.id, path: value.path }
      }
    }
  } catch (_error) {
    // Transport failures retain the host's existing owned-original preview.
  } finally { clearTimeout(timeout) }
  if (!current()) return
  if (resolved?.path != null) await openFile(resolved.path)
  else fallback(resolved?.id)
}
