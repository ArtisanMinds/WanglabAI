/** OpenWebUI owns folder choices and applies their resident conversation binding. */
import type { Context } from '@deepseek-ai/cordis'
import { createSnapshotStore } from '@deepseek-ai/dsh-client-store'

interface Folder { id: string; name: string; label?: string; parentId?: string | null }
/** A directory inside a Folder's workspace that has no Folder of its own. */
export interface Subdirectory { parentId: string; name: string }
interface Binding {
  chatId: string; sessionId: string; root: string; chatPath: string
  folderId: string | null; locked: boolean; folders: readonly Folder[]
}
interface EmbeddedWindow extends Window {
  __WANGH_WORKSPACE__?: unknown
  __DSH_BASE_PATH__?: string
  __DSH_EMBED_HOST__?: Window
}

function bindingFrom(value: unknown): Binding | null {
  if (typeof value !== 'object' || value === null) return null
  const row = value as Record<string, unknown>
  if (typeof row.chatId !== 'string' || typeof row.sessionId !== 'string'
    || typeof row.root !== 'string' || typeof row.chatPath !== 'string'
    || typeof row.locked !== 'boolean' || !Array.isArray(row.folders)
    || (row.folderId != null && typeof row.folderId !== 'string')) return null
  const folders: Folder[] = []
  for (const value of row.folders) {
    if (typeof value !== 'object' || value === null) return null
    const folder = value as Record<string, unknown>
    if (typeof folder.id !== 'string' || typeof folder.name !== 'string') return null
    folders.push({ id: folder.id, name: folder.name, parentId: typeof folder.parentId === 'string' ? folder.parentId : null,
      ...(typeof folder.label === 'string' ? { label: folder.label } : {}) })
  }
  return { chatId: row.chatId, sessionId: row.sessionId, root: row.root,
    chatPath: row.chatPath, locked: row.locked, folderId: row.folderId ?? null, folders }
}

/** Restore the host folder catalog listener and the existing workspace PUT action.
 * @param ctx - owning plugin scope.
 * @param failed - current localized fallback for a rejected request.
 * @returns observable binding and the host-owned selection action.
 */
export function installEmbeddedWorkspace(ctx: Context, failed: () => string) {
  const host = window as EmbeddedWindow
  const parent = host.__DSH_EMBED_HOST__ ?? host.parent
  const state = createSnapshotStore({ binding: bindingFrom(host.__WANGH_WORKSPACE__), pending: false })
  let request: AbortController | undefined
  ctx.effect(() => {
    const bound = (event: Event): void => {
      const binding = bindingFrom((event as CustomEvent<unknown>).detail)
      if (binding === null) return
      request?.abort()
      state.set({ binding, pending: false })
    }
    const catalog = (event: MessageEvent): void => {
      if (event.origin !== host.location.origin || event.source !== parent
        || typeof event.data !== 'object' || event.data === null) return
      const data = event.data as Record<string, unknown>
      const current = state.getSnapshot()
      if (current.binding === null || data.type !== 'wangh:dsh:folder-catalog'
        || data.chatId !== current.binding.chatId || data.sessionId !== current.binding.sessionId) return
      const binding = bindingFrom({ ...current.binding, folders: data.folders })
      if (binding !== null) state.set({ ...current, binding })
    }
    host.addEventListener('wangh:workspace-bound', bound)
    host.addEventListener('message', catalog)
    return () => {
      request?.abort()
      host.removeEventListener('wangh:workspace-bound', bound)
      host.removeEventListener('message', catalog)
    }
  }, 'ui-conversation: embedded folder catalog')

  async function bind(selection: Record<string, unknown>): Promise<void> {
    const current = state.getSnapshot()
    const binding = current.binding
    if (binding === null || current.pending || binding.locked) return
    const basePath = host.__DSH_BASE_PATH__
    if (basePath === undefined || !basePath.startsWith('/') || basePath.startsWith('//')) throw new Error(failed())
    const controller = new AbortController()
    request = controller
    state.set({ ...current, pending: true })
    try {
      const response = await fetch(`${basePath}/_wangh/workspace`, {
        method: 'PUT', credentials: 'same-origin', signal: controller.signal,
        headers: { Accept: 'application/json', 'Content-Type': 'application/json' },
        body: JSON.stringify(selection),
      })
      const value: unknown = await response.json()
      if (!response.ok) {
        const detail = typeof value === 'object' && value !== null ? (value as { detail?: unknown }).detail : undefined
        throw new Error(typeof detail === 'string' ? detail : failed())
      }
      const next = bindingFrom(value)
      controller.signal.throwIfAborted()
      if (next === null || next.chatId !== binding.chatId) throw new Error(failed())
      parent.dispatchEvent(new CustomEvent('wangh:workspace-bound', { detail: value }))
    } catch (error) {
      if (!controller.signal.aborted) { state.set({ ...current, pending: false }); throw error }
    }
  }

  return {
    state,
    create(): void {
      const { binding, pending } = state.getSnapshot()
      if (binding === null || pending || binding.locked) return
      parent.postMessage({ type: 'wangh:dsh:create-folder',
        chatId: binding.chatId, sessionId: binding.sessionId }, host.location.origin)
    },
    /** Directories inside Folder workspaces that are not Folders yet; empty when unavailable. */
    async subdirectories(signal: AbortSignal): Promise<readonly Subdirectory[]> {
      const basePath = host.__DSH_BASE_PATH__
      if (basePath === undefined || !basePath.startsWith('/') || basePath.startsWith('//')) return []
      const response = await fetch(`${basePath}/_wangh/workspace/subdirectories`, { method: 'POST', credentials: 'same-origin', signal })
      if (!response.ok) return []
      const value: unknown = await response.json()
      const current = state.getSnapshot()
      if (current.binding !== null && typeof value === 'object' && value !== null && 'folders' in value) {
        const binding = bindingFrom({ ...current.binding, folders: value.folders })
        if (binding !== null) state.set({ ...current, binding })
        if ('changed' in value && value.changed === true) parent.dispatchEvent(new CustomEvent('wangh:folders-changed'))
      }
      const rows = typeof value === 'object' && value !== null ? (value as { directories?: unknown }).directories : undefined
      return Array.isArray(rows) ? rows.filter((row): row is Subdirectory => typeof row === 'object' && row !== null
        && typeof (row as Subdirectory).parentId === 'string' && typeof (row as Subdirectory).name === 'string') : []
    },
    /** Make an existing subdirectory its own Folder and run this conversation there. */
    async selectSubdirectory(directory: Subdirectory): Promise<void> {
      await bind({ createFolder: { name: directory.name, parentId: directory.parentId } })
      parent.dispatchEvent(new CustomEvent('wangh:folders-changed'))
    },
    async select(folderId: string | null): Promise<void> {
      const { binding, pending } = state.getSnapshot()
      if (binding === null || pending || binding.locked || binding.folderId === folderId) return
      if (folderId !== null && !binding.folders.some(folder => folder.id === folderId)) throw new Error(failed())
      await bind({ folderId, projectId: null })
    },
  }
}
