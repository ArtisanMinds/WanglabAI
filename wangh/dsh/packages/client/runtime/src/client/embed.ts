/**
 * Browser-owned embedding facts shared by the runtime and the shell.
 *
 * WangH mounts DSH in a same-origin surface and supplies these values before
 * the client bundle boots.  Keeping the reads in one tiny module avoids each
 * plugin inventing a slightly different fallback (and, importantly, keeps a
 * missing namespace backwards compatible with standalone DSH).
 */
import type { SessionId } from '@deepseek-ai/dsh-api-remotes/client'

interface DshEmbedGlobals {
  __DSH_STORAGE_NAMESPACE__?: unknown
  __DSH_SESSION_ID__?: unknown
  __DSH_WORKSPACE_ROOT__?: unknown
  __DSH_EMBEDDED__?: unknown
}

function globals(): DshEmbedGlobals {
  return globalThis as typeof globalThis & DshEmbedGlobals
}

/**
 * Return the non-empty storage namespace supplied by the embedding host.
 * @returns the namespace, or `undefined` outside a namespaced embed.
 */
export function dshStorageNamespace(): string | undefined {
  const value = globals().__DSH_STORAGE_NAMESPACE__
  if (typeof value !== 'string') return undefined
  const namespace = value.trim()
  return namespace === '' ? undefined : namespace
}

/**
 * Resolve one logical DSH persistence name to its browser storage key.
 * Standalone DSH deliberately keeps its historical keys; embedded DSH gets a
 * host namespace so two WangH users can share an origin without state leaks.
 * @param name - logical DSH persistence name.
 * @returns the standalone or host-namespaced browser storage key.
 */
export function dshStorageKey(name: string): string {
  const namespace = dshStorageNamespace()
  if (namespace === undefined) return name
  // Production keys already live below `dsh.*`; insert the user namespace
  // into that root instead of producing a misleading `dsh.<ns>.dsh.*` key.
  const suffix = name.startsWith('dsh.') ? name.slice('dsh.'.length) : name
  return `dsh.${namespace}.${suffix}`
}

/**
 * Session selected by an embedding host, if one was supplied.
 * @returns the injected session id, or `undefined` when absent.
 */
export function dshInjectedSessionId(): SessionId | undefined {
  const value = globals().__DSH_SESSION_ID__
  if (typeof value !== 'string') return undefined
  const sessionId = value.trim()
  return sessionId === '' ? undefined : sessionId as SessionId
}

/**
 * Working directory selected by the embedding WangH chat, when supplied.
 * @returns the injected workspace root, or `undefined` when absent.
 */
export function dshInjectedWorkspaceRoot(): string | undefined {
  const value = globals().__DSH_WORKSPACE_ROOT__
  if (typeof value !== 'string') return undefined
  const root = value.trim()
  return root === '' ? undefined : root
}

/**
 * Whether the shell is running as a WangH-embedded DSH surface.
 * @returns `true` only when the embedding host explicitly enables the mode.
 */
export function dshEmbedded(): boolean {
  return globals().__DSH_EMBEDDED__ === true
}
