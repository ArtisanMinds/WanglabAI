/** Account-scoped file operations use the existing BFF and Executor routes. */
import type { WorkspaceEdit } from '@deepseek-ai/dsh-client-ui-primitives'
import type { CompareWorkspaceFiles } from './file-comparison.ts'
import { parseFileComparison } from './file-comparison.ts'
import { MAX_UPLOAD_BYTES, uploadRequest } from '@deepseek-ai/dsh-client-ui-primitives'

/** A live executor still needs the workspace archive endpoint. */
export class WorkspaceUpdatingError extends Error {}

/** Narrow browser face; every operation captures its conversation URL. */
export interface WorkspaceOperations {
  listChanges?: () => WorkspaceEdit[]
  compare: CompareWorkspaceFiles
  binding: (signal: AbortSignal) => Promise<{ root: string; uploadEnabled: boolean; availableBytes?: number }>
  mkdir: (path: string, name: string, signal: AbortSignal) => Promise<void>
  /** Create an empty file without replacing an existing entry. */
  createFile: (path: string, name: string, signal: AbortSignal) => Promise<void>
  /** @returns the recycle-bin id when `action` is `trash`, for {@link WorkspaceOperations.restore}. */
  change: (path: string, action: 'rename' | 'move' | 'trash', name: string, signal: AbortSignal) => Promise<string | undefined>
  /** Undo one move to trash, returning the entry to `path`. */
  restore: (path: string, trashId: string, signal: AbortSignal) => Promise<void>
  upload: (path: string, file: File, signal: AbortSignal, progress: (loaded: number, total: number) => void, relativePath?: string) => Promise<void>
  download: (path: string) => string
  /** Download one original file or one ZIP of the selected files and directories. */
  downloadEntries: (entries: readonly { path: string; name: string; directory: boolean }[], signal: AbortSignal) => Promise<void>
}

/** Bind file controls to one captured embedded surface, never the current URL after an await. */
export function createWorkspaceOperations(base: URL, failed: string): WorkspaceOperations {
  const globals = globalThis as { __DSH_STORAGE_NAMESPACE__?: string }
  const account = globals.__DSH_STORAGE_NAMESPACE__
  const foldersChanged = (): void => {
    const host = window as Window & { __DSH_EMBED_HOST__?: Window }
    ;(host.__DSH_EMBED_HOST__ ?? host.parent).dispatchEvent(new CustomEvent('wangh:folders-changed'))
  }
  const checkAccount = (): void => {
    if (globals.__DSH_STORAGE_NAMESPACE__ !== account) throw new Error(failed)
  }
  const endpoint = (path: string): URL => {
    checkAccount()
    return new URL(`_wangh/workspace/${path}`, base)
  }
  const check = async (response: Response): Promise<unknown> => {
    const value: unknown = await response.json()
    checkAccount()
    if (!response.ok) {
      const detail = value !== null && typeof value === 'object' && 'detail' in value ? value.detail : undefined
      if (detail !== null && typeof detail === 'object' && 'code' in detail && detail.code === 'workspace-updating') throw new WorkspaceUpdatingError()
      throw new Error(typeof detail === 'string' ? detail : failed)
    }
    return value
  }
  const post = async (path: string, body: object, signal: AbortSignal): Promise<unknown> =>
    check(await fetch(endpoint(path), { method: 'POST', credentials: 'same-origin',
      headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body), signal }))
  const downloadUrl = (path: string): string => { const url = endpoint('download'); url.searchParams.set('path', path); return url.href }
  const handoff = (url: string, name: string): void => {
    const anchor = document.createElement('a')
    anchor.href = url; anchor.download = name
    document.body.append(anchor); anchor.click(); anchor.remove()
  }
  return {
    compare: async (original, revised, ignoreWhitespace, signal) => {
      const value = await check(await fetch(endpoint('compare'), { method: 'POST', credentials: 'same-origin', signal,
        headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ original, revised, ignore_whitespace: ignoreWhitespace }) }))
      const result = parseFileComparison(value)
      if (result === null) throw new Error(failed)
      return result
    },
    binding: async (signal) => {
      checkAccount()
      const [value, quota] = await Promise.all([
        fetch(new URL('_wangh/workspace', base), { credentials: 'same-origin', signal }).then(check),
        fetch(endpoint('storage'), { credentials: 'same-origin', signal }).then(check),
      ])
      if (value === null || typeof value !== 'object' || !('root' in value) || typeof value.root !== 'string') throw new Error(failed)
      const uploadEnabled = value.root.trim() !== ''
      const result: { root: string; uploadEnabled: boolean; availableBytes?: number } = { root: value.root, uploadEnabled }
      if (quota !== null && typeof quota === 'object' && 'available_bytes' in quota && typeof quota.available_bytes === 'number'
        && 'metered' in quota && quota.metered === true) result.availableBytes = quota.available_bytes
      return result
    },
    mkdir: async (path, name, signal) => { await post('mkdir', { path, name }, signal); foldersChanged() },
    createFile: async (path, name, signal) => {
      const url = endpoint('create'); url.searchParams.set('directory', path)
      await check(await uploadRequest(url.href, new File([], name), signal, () => {}))
    },
    change: async (path, action, name, signal) => {
      const value = await post('entry', { path, action, ...(action === 'move' ? { destination: name } : { name }) }, signal)
      if (action !== 'trash') foldersChanged()
      return value !== null && typeof value === 'object' && 'trash_id' in value && typeof value.trash_id === 'string'
        ? value.trash_id : undefined
    },
    restore: async (path, trashId, signal) => { await post('entry', { path, action: 'restore', trash_id: trashId }, signal) },
    upload: async (directory, file, signal, progress, relativePath) => {
      if (file.size > MAX_UPLOAD_BYTES) throw new Error(failed)
      const url = endpoint('upload'); url.searchParams.set('directory', directory)
      if (relativePath !== undefined) url.searchParams.set('relative_path', relativePath)
      const value = await check(await uploadRequest(url.href, file, signal, progress))
      if (value !== null && typeof value === 'object' && 'folders_changed' in value && value.folders_changed) foldersChanged()
    },
    download: downloadUrl,
    downloadEntries: async (entries, signal) => {
      if (entries.length === 0) return
      const only = entries.length === 1 ? entries[0] : undefined
      if (only !== undefined && !only.directory) {
        const url = downloadUrl(only.path)
        const response = await fetch(url, { method: 'HEAD', credentials: 'same-origin', signal })
        checkAccount(); signal.throwIfAborted()
        if (!response.ok) throw new Error(failed)
        handoff(url, only.name)
        return
      }
      const response = await fetch(endpoint('archive'), { method: 'POST', credentials: 'same-origin', signal,
        headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ entries: entries.map(({ path, name }) => ({ path, name })) }) })
      if (!response.ok) { await check(response); return }
      const blob = await response.blob()
      checkAccount(); signal.throwIfAborted()
      const url = URL.createObjectURL(blob)
      handoff(url, 'download.zip')
      // The browser takes ownership asynchronously after the anchor gesture.
      setTimeout(() => { URL.revokeObjectURL(url) }, 60_000)
    },
  }
}
