/** Account-scoped file operations use the existing BFF and Executor routes. */
import type { WorkspaceEdit } from '@deepseek-ai/dsh-client-ui-primitives'
import type { CompareWorkspaceFiles } from './file-comparison.ts'
import { parseFileComparison } from './file-comparison.ts'
import { MAX_UPLOAD_BYTES, uploadRequest } from '@deepseek-ai/dsh-client-ui-primitives'

/** Narrow browser face; every operation captures its conversation URL. */
export interface WorkspaceOperations {
  listChanges?: () => WorkspaceEdit[]
  compare: CompareWorkspaceFiles
  binding: (signal: AbortSignal) => Promise<{ root: string; uploadEnabled: boolean; availableBytes?: number }>
  mkdir: (path: string, name: string, signal: AbortSignal) => Promise<void>
  change: (path: string, action: 'rename' | 'trash', name: string, signal: AbortSignal) => Promise<void>
  upload: (path: string, file: File, signal: AbortSignal, progress: (loaded: number, total: number) => void) => Promise<void>
  download: (path: string) => string
}

/** Bind file controls to one captured embedded surface, never the current URL after an await. */
export function createWorkspaceOperations(base: URL, failed: string): WorkspaceOperations {
  const globals = globalThis as { __DSH_STORAGE_NAMESPACE__?: string }
  const account = globals.__DSH_STORAGE_NAMESPACE__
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
      throw new Error(typeof detail === 'string' ? detail : failed)
    }
    return value
  }
  const post = async (path: string, body: object, signal: AbortSignal): Promise<void> => {
    await check(await fetch(endpoint(path), { method: 'POST', credentials: 'same-origin',
      headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body), signal }))
  }
  return {
    compare: async (original, revised, ignoreWhitespace, signal) => {
      const value = await check(await fetch(endpoint('compare'), { method: 'POST', credentials: 'same-origin', signal,
        headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ original, revised, ignore_whitespace: ignoreWhitespace }) }))
      const result = parseFileComparison(value)
      if (result === null) throw new Error(failed)
      return result
    },
    binding: async signal => {
      checkAccount()
      const value = await check(await fetch(new URL('_wangh/workspace', base), { credentials: 'same-origin', signal }))
      if (value === null || typeof value !== 'object' || !('root' in value) || typeof value.root !== 'string') throw new Error(failed)
      const uploadEnabled = value.root.trim() !== ''
      const result: { root: string; uploadEnabled: boolean; availableBytes?: number } = { root: value.root, uploadEnabled }
      const quota = await check(await fetch(endpoint('storage'), { credentials: 'same-origin', signal }))
      if (quota !== null && typeof quota === 'object' && 'available_bytes' in quota && typeof quota.available_bytes === 'number'
        && 'metered' in quota && quota.metered === true) result.availableBytes = quota.available_bytes
      return result
    },
    mkdir: (path, name, signal) => post('mkdir', { path, name }, signal),
    change: (path, action, name, signal) => post('entry', { path, action, name }, signal),
    upload: async (directory, file, signal, progress) => {
      if (file.size > MAX_UPLOAD_BYTES) throw new Error(failed)
      const url = endpoint('upload'); url.searchParams.set('directory', directory)
      await check(await uploadRequest(url.href, file, signal, progress))
    },
    download: path => { const url = endpoint('download'); url.searchParams.set('path', path); return url.href },
  }
}
