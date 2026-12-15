import { rememberWorkspaceEdit, uploadRequest } from '@deepseek-ai/dsh-client-ui-primitives/client'

/**
 * Bind writes to the current embedded account and workspace.
 * @param failed - localized write failure message.
 * @returns a save callback for a writable embedded workspace, or no callback.
 */
export function workspaceWriter(failed: () => string): {
  saveFile?: (path: string, text: string, previousText: string) => Promise<void>
  readBytes?: (path: string, signal: AbortSignal) => Promise<{ data: Uint8Array<ArrayBuffer>; version: string }>
  saveBytes?: (path: string, bytes: Uint8Array<ArrayBuffer>, version: string, signal: AbortSignal, mime?: string) => Promise<void>
} {
  const host = globalThis as { __DSH_EMBEDDED__?: boolean; __DSH_READ_ONLY__?: boolean; __DSH_STORAGE_NAMESPACE__?: string }
  if (host.__DSH_EMBEDDED__ !== true || host.__DSH_READ_ONLY__ === true) return {}
  const base = new URL(document.baseURI)
  const namespace = host.__DSH_STORAGE_NAMESPACE__
  const editKey = `wanglab.workspace-edits.${namespace}:${base.pathname}`
  return { readBytes: async (path, signal) => {
    if (document.baseURI !== base.href || host.__DSH_STORAGE_NAMESPACE__ !== namespace) throw new Error(failed())
    const endpoint = new URL('_wangh/workspace/download', base)
    endpoint.searchParams.set('path', path)
    const response = await fetch(endpoint, { credentials: 'same-origin', cache: 'no-store', signal })
    const version = response.headers.get('ETag')
    if (!response.ok || version === null) throw new Error(failed())
    const data = new Uint8Array(await response.arrayBuffer())
    if (document.baseURI !== base.href || host.__DSH_STORAGE_NAMESPACE__ !== namespace) throw new Error(failed())
    return { data, version }
  }, saveBytes: async (path, bytes, version, signal, mime = 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet') => {
    if (document.baseURI !== base.href || host.__DSH_STORAGE_NAMESPACE__ !== namespace) throw new Error(failed())
    const split = path.lastIndexOf('/')
    const endpoint = new URL(/\.(doc|ppt)$/iu.test(path) ? '_wangh/workspace/office/upload' : '_wangh/workspace/upload', base)
    endpoint.searchParams.set('directory', split < 0 ? '.' : path.slice(0, split) || '/')
    const response = await uploadRequest(endpoint.href, new File([bytes], path.slice(split + 1), {
      type: mime,
    }), signal, undefined, { 'If-Match': version })
    if (!response.ok) throw new Error(response.status === 412 ? 'conflict' : failed())
  }, saveFile: async (path: string, text: string, previousText: string): Promise<void> => {
    if (document.baseURI !== base.href || host.__DSH_STORAGE_NAMESPACE__ !== namespace) throw new Error(failed())
    const response = await fetch(new URL('_wangh/workspace/write', base), {
      method: 'POST', credentials: 'same-origin', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ path, content: text }),
    })
    if (!response.ok) throw new Error(failed())
    if (document.baseURI === base.href && host.__DSH_STORAGE_NAMESPACE__ === namespace) rememberWorkspaceEdit(editKey, path, previousText, text)
  } }
}
