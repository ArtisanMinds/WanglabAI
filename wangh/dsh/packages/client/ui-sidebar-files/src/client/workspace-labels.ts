/** Display names from the existing host workspace binding and folder catalog. */
import type { Context } from '@deepseek-ai/cordis'
import { createSnapshotStore } from '@deepseek-ai/dsh-client-store'

/** Current host binding; the folder root can differ from the immutable Session cwd. */
export interface WorkspaceLabel {
  root: string
  label: string | null
  scope: string
  folderId: string | null
  folderRoot: string | null
}

/**
 * Preserve folder names by Session across host binding and catalog updates.
 * @param ctx - client lifetime for host event listeners.
 * @returns the embedded display-name store.
 */
export function installWorkspaceLabels(ctx: Context) {
  const embedded = (globalThis as { __DSH_EMBEDDED__?: boolean }).__DSH_EMBEDDED__ === true
  const state = createSnapshotStore<{
    embedded: boolean
    bySession: Record<string, WorkspaceLabel>
  }>({
    embedded, bySession: {},
  })
  if (!embedded) return state
  const host = window as Window & { __WANGH_WORKSPACE__?: unknown; __DSH_EMBED_HOST__?: Window }
  let binding: Record<string, unknown> | undefined
  const update = (value: unknown): void => {
    if (typeof value !== 'object' || value === null) return
    const row = value as Record<string, unknown>
    if (typeof row.sessionId !== 'string' || typeof row.root !== 'string' || !Array.isArray(row.folders)
      || (row.folderId != null && typeof row.folderId !== 'string')) return
    const folder = row.folders.find((value: unknown) => typeof value === 'object' && value !== null
      && (value as Record<string, unknown>).id === row.folderId) as Record<string, unknown> | undefined
    binding = row
    const current = state.getSnapshot()
    const scope = JSON.stringify([row.chatId, row.folderId ?? null])
    const previous = current.bySession[row.sessionId]
    const label = typeof folder?.name === 'string' ? folder.name
      : typeof folder?.label === 'string' ? folder.label.split(' / ').at(-1) ?? null
        : row.folderId != null && previous?.scope === scope ? previous.label : null
    // Rename catalogs can omit roots; retain only the root confirmed for this binding.
    const folderRoot = typeof folder?.root === 'string' ? folder.root
      : previous?.scope === scope ? previous.folderRoot : null
    state.set({ ...current, bySession: { ...current.bySession, [row.sessionId]: {
      root: row.root, label, scope, folderId: typeof row.folderId === 'string' ? row.folderId : null,
      folderRoot: row.folderId == null ? null : folderRoot,
    } } })
  }
  update(host.__WANGH_WORKSPACE__)
  ctx.effect(() => {
    const bound = (event: Event): void => { update((event as CustomEvent<unknown>).detail) }
    const catalog = (event: MessageEvent): void => {
      if (event.origin !== host.location.origin || event.source !== (host.__DSH_EMBED_HOST__ ?? host.parent)
        || typeof event.data !== 'object' || event.data === null || binding === undefined) return
      const row = event.data as Record<string, unknown>
      if (row.type === 'wangh:dsh:folder-catalog' && row.chatId === binding.chatId && row.sessionId === binding.sessionId) {
        update({ ...binding, folders: row.folders })
      }
    }
    host.addEventListener('wangh:workspace-bound', bound)
    host.addEventListener('message', catalog)
    return () => { host.removeEventListener('wangh:workspace-bound', bound); host.removeEventListener('message', catalog) }
  }, 'sidebar-files: workspace labels')
  return state
}
