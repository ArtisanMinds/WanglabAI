import { rememberWorkspaceEdit } from '@deepseek-ai/dsh-client-ui-primitives'

/**
 * Bind writes to the current embedded account and workspace.
 * @param failed - localized write failure message.
 * @returns a save callback for a writable embedded workspace, or no callback.
 */
export function workspaceWriter(failed: () => string): {
  saveFile?: (path: string, text: string, previousText: string) => Promise<void>
} {
  const host = globalThis as { __DSH_EMBEDDED__?: boolean; __DSH_READ_ONLY__?: boolean; __DSH_STORAGE_NAMESPACE__?: string }
  if (host.__DSH_EMBEDDED__ !== true || host.__DSH_READ_ONLY__ === true) return {}
  const base = new URL(document.baseURI)
  const namespace = host.__DSH_STORAGE_NAMESPACE__
  const editKey = `wanglab.workspace-edits.${namespace}:${base.pathname}`
  return { saveFile: async (path: string, text: string, previousText: string): Promise<void> => {
    if (document.baseURI !== base.href || host.__DSH_STORAGE_NAMESPACE__ !== namespace) throw new Error(failed())
    const response = await fetch(new URL('_wangh/workspace/write', base), {
      method: 'POST', credentials: 'same-origin', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ path, content: text }),
    })
    if (!response.ok) throw new Error(failed())
    if (document.baseURI === base.href && host.__DSH_STORAGE_NAMESPACE__ === namespace) rememberWorkspaceEdit(editKey, path, previousText, text)
  } }
}
