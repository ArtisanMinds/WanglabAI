/**
 * Browser-owned embedding facts shared by the runtime and the shell.
 *
 * WangH mounts DSH in a same-origin surface and supplies these values before
 * the client bundle boots.  Keeping the reads in one tiny module avoids each
 * plugin inventing a slightly different fallback (and, importantly, keeps a
 * missing namespace backwards compatible with standalone DSH).
 */
import type { SessionId } from '@deepseek-ai/dsh-session/types'

interface DshEmbedGlobals {
  __DSH_BASE_PATH__?: unknown
  __DSH_STORAGE_NAMESPACE__?: unknown
  __DSH_MODEL_DIRECTORY_CACHE_KEY__?: unknown
  __DSH_MODEL_DIRECTORY_REVISION__?: unknown
  __DSH_SESSION_ID__?: unknown
  __DSH_WORKSPACE_ROOT__?: unknown
  __DSH_EMBEDDED__?: unknown
  __DSH_READ_ONLY__?: unknown
  __WANGH_WORKSPACE__?: unknown
  __DSH_MODEL_DESCRIPTION__?: unknown
  __DSH_MODEL_IDENTITY__?: unknown
  __DSH_MODEL_ICON_URL__?: unknown
  __DSH_MODEL_ICON_BY_ID__?: unknown
  __WANGH_CHAT_TITLE__?: unknown
  __DSH_CONVERSATION_HEADING__?: unknown
  __DSH_EMBED_HOST__?: Window
}

/** Host-to-frame resident runtime retarget message. */
export const DSH_EMBEDDED_REBIND_MESSAGE = 'wangh:dsh:chat-rebind'
/** Frame acknowledgement after accepting a resident runtime retarget. */
export const DSH_EMBEDDED_REBOUND_MESSAGE = 'wangh:dsh:chat-rebound'
/** Host title projection for the current embedded chat. */
export const DSH_EMBEDDED_CHAT_TITLE_MESSAGE = 'wangh:dsh:chat-title'
/** Browser event emitted after the host title projection changes. */
export const DSH_EMBEDDED_CHAT_TITLE_EVENT = 'wangh:chat-title'
/** Frame-to-host notification emitted after each accepted browser prompt. */
export const DSH_EMBEDDED_PROMPT_ACCEPTED_MESSAGE = 'wangh:dsh:prompt-accepted'

/** Validated WangH chat target applied to the resident runtime. */
export interface DshEmbeddedTarget {
  requestId: string
  basePath: string
  sessionId: SessionId
  workspaceRoot: string
  modelId: string
  isImageModel?: boolean
  /** Host title when supplied; omission preserves an unchanged Session's title. */
  chatTitle?: string
  /** Replaced Session whose rendered view can stay until this target is ready. */
  replacesSessionId?: SessionId
  /** The host route represents an unmaterialized, empty conversation. */
  blank: boolean
  workspace: Record<string, unknown>
  /** Host-authored identity and revision of the permission-filtered model directory. */
  modelDirectory?: DshModelDirectoryScope
}

/** Permission-filtered catalog identity supplied by WangH. */
export interface DshModelDirectoryScope {
  readonly cacheKey: string
  readonly revision: string
}

function modelDirectoryScope(cacheKey: unknown, revision: unknown): DshModelDirectoryScope | undefined {
  if (typeof cacheKey !== 'string' || cacheKey.trim() === ''
    || typeof revision !== 'string' || revision.trim() === '') return undefined
  return { cacheKey, revision }
}

/**
 * Read the host-authored model directory authority for the current embedded target.
 * @returns the current scope, or undefined outside an embed or without both fields.
 */
export function dshEmbeddedModelDirectoryScope(): DshModelDirectoryScope | undefined {
  const host = globals()
  if (!dshEmbedded()) return undefined
  return modelDirectoryScope(host.__DSH_MODEL_DIRECTORY_CACHE_KEY__, host.__DSH_MODEL_DIRECTORY_REVISION__)
}

function globals(): DshEmbedGlobals {
  return globalThis as typeof globalThis & DshEmbedGlobals
}

/**
 * Whether the embedding host exposes a conversation for inspection only.
 * @returns true when the host disabled conversation mutations.
 */
export function dshReadOnly(): boolean {
  return globals().__DSH_READ_ONLY__ === true
}

function validBasePath(value: unknown): value is string {
  return typeof value === 'string'
    && value.startsWith('/')
    && !value.startsWith('//')
    && !value.includes('?')
    && !value.includes('#')
    && !value.split('/').some(part => part === '.' || part === '..')
}

function normalizeEmbeddedChatTitle(value: unknown): string | undefined {
  if (typeof value !== 'string') return undefined
  const title = value.trim()
  if (title === '' || ['new chat', 'untitled conversation'].includes(title.toLowerCase())
    || title === '新对话' || title === '未命名对话' || /^\d+$/u.test(title)) return undefined
  return title
}

/**
 * Validate one same-origin host request to retarget the resident DSH runtime.
 * @param event - candidate host message.
 * @param parent - expected embedding window.
 * @param origin - expected embedding origin.
 * @returns the validated target, or `null` for an unrelated or invalid message.
 */
export function dshEmbeddedTargetMessage(
  event: Pick<MessageEvent, 'origin' | 'source' | 'data'>,
  parent: MessageEventSource,
  origin: string,
): DshEmbeddedTarget | null {
  if (event.origin !== origin || event.source !== parent
    || typeof event.data !== 'object' || event.data === null) return null
  const data = event.data as Record<string, unknown>
  const workspace = data.workspace
  if (data.type !== DSH_EMBEDDED_REBIND_MESSAGE
    || typeof data.requestId !== 'string' || !/^[A-Za-z0-9-]{1,128}$/.test(data.requestId)
    || !validBasePath(data.basePath)
    || typeof data.sessionId !== 'string' || !/^[A-Za-z0-9._:-]{1,256}$/.test(data.sessionId)
    || typeof data.workspaceRoot !== 'string' || data.workspaceRoot.trim() === ''
    || typeof data.modelId !== 'string' || data.modelId.trim() === ''
    || typeof workspace !== 'object' || workspace === null
    || (workspace as Record<string, unknown>).sessionId !== data.sessionId
    || (workspace as Record<string, unknown>).root !== data.workspaceRoot) return null
  const chatTitle = normalizeEmbeddedChatTitle(data.chatTitle)
  const modelDirectory = modelDirectoryScope(
    (workspace as Record<string, unknown>).modelDirectoryCacheKey,
    (workspace as Record<string, unknown>).modelDirectoryRevision,
  )
  return {
    requestId: data.requestId,
    basePath: data.basePath,
    sessionId: data.sessionId as SessionId,
    workspaceRoot: data.workspaceRoot,
    modelId: data.modelId,
    ...(typeof data.isImageModel === 'boolean' ? { isImageModel: data.isImageModel } : {}),
    ...(chatTitle === undefined ? {} : { chatTitle }),
    ...(typeof data.replacesSessionId === 'string' && /^[A-Za-z0-9._:-]{1,256}$/.test(data.replacesSessionId)
      ? { replacesSessionId: data.replacesSessionId as SessionId } : {}),
    blank: (workspace as Record<string, unknown>).chatPath === '/',
    workspace: workspace as Record<string, unknown>,
    ...(modelDirectory === undefined ? {} : { modelDirectory }),
  }
}

/**
 * Commit a validated target before hot-retargeting the resident runtime.
 * @param target - host-selected chat, session, workspace, and model.
 * @returns whether the chat-scoped event stream target changed.
 */
export function setDshEmbeddedTarget(target: DshEmbeddedTarget): boolean {
  const host = globals()
  const transportChanged = host.__DSH_BASE_PATH__ !== target.basePath
    || host.__DSH_SESSION_ID__ !== target.sessionId
  const identity = host.__DSH_MODEL_IDENTITY__
  const model = typeof identity === 'object' && identity !== null ? identity as Record<string, unknown> : undefined
  const modelChanged = transportChanged || model?.model !== target.modelId
    || (target.isImageModel !== undefined && (model?.isImageModel === true) !== target.isImageModel)
  host.__DSH_BASE_PATH__ = target.basePath
  // All upstream Remote and file transports use the document-relative API.
  // Retarget that one base rather than wrapping Fetch in each UI plugin.
  if (typeof document !== 'undefined') {
    const base = document.querySelector('base')
    if (base !== null) base.href = `${target.basePath.replace(/\/+$/, '')}/`
  }
  host.__DSH_SESSION_ID__ = target.sessionId
  host.__DSH_WORKSPACE_ROOT__ = target.workspaceRoot
  host.__WANGH_WORKSPACE__ = target.workspace
  host.__DSH_MODEL_DIRECTORY_CACHE_KEY__ = target.modelDirectory?.cacheKey
  host.__DSH_MODEL_DIRECTORY_REVISION__ = target.modelDirectory?.revision
  if (transportChanged || target.chatTitle !== undefined) setDshEmbeddedChatTitle(target.chatTitle)
  if (modelChanged) {
    updateDshEmbeddedModelMetadata(target.sessionId, { provider: 'wangh', model: target.modelId, isImageModel: target.isImageModel })
  }
  return transportChanged
}

/**
 * Validate one same-origin host title projection for the current session.
 * @param event - candidate host message.
 * @param parent - expected embedding window.
 * @param origin - expected embedding origin.
 * @returns the validated title update, or `null` for an unrelated or invalid message.
 */
export function dshEmbeddedChatTitleMessage(
  event: Pick<MessageEvent, 'origin' | 'source' | 'data'>,
  parent: MessageEventSource,
  origin: string,
): { title?: string } | null {
  if (event.origin !== origin || event.source !== parent
    || typeof event.data !== 'object' || event.data === null) return null
  const data = event.data as Record<string, unknown>
  if (data.type !== DSH_EMBEDDED_CHAT_TITLE_MESSAGE
    || data.sessionId !== globals().__DSH_SESSION_ID__
    || (data.title !== null && typeof data.title !== 'string')) return null
  const title = normalizeEmbeddedChatTitle(data.title)
  return title === undefined ? {} : { title }
}

/**
 * Publish the embedding host's current title to embedded UI surfaces.
 * @param title - current host-owned title, or `undefined` to clear it.
 */
export function setDshEmbeddedChatTitle(title: string | undefined): void {
  const host = globals()
  const normalized = normalizeEmbeddedChatTitle(title)
  if (normalized === undefined) delete host.__WANGH_CHAT_TITLE__
  else host.__WANGH_CHAT_TITLE__ = normalized
  if (typeof window !== 'undefined') window.dispatchEvent(new Event(DSH_EMBEDDED_CHAT_TITLE_EVENT))
}

/**
 * Read the current OpenWebUI-owned title for an embedded WangH chat.
 * @returns the normalized title when the host supplied one.
 */
export function dshEmbeddedChatTitle(): string | undefined {
  return normalizeEmbeddedChatTitle(globals().__WANGH_CHAT_TITLE__)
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
 * Whether the host route is still an unmaterialized conversation draft.
 * @returns the host-owned blank state, or `undefined` without a binding.
 */
export function dshInjectedSessionBlank(): boolean | undefined {
  const workspace = globals().__WANGH_WORKSPACE__
  if (typeof workspace !== 'object' || workspace === null) return undefined
  const chatPath = (workspace as { chatPath?: unknown }).chatPath
  if (typeof chatPath !== 'string' || chatPath.trim() === '') return undefined
  return chatPath === '/'
}

/**
 * Publish accepted activity and materialize the current draft on its first prompt.
 * @param sessionId - the accepted session; another active draft is left unchanged.
 */
export function publishDshEmbeddedPromptAccepted(sessionId: SessionId): void {
  const host = globals()
  if (typeof window === 'undefined') return
  const parent = host.__DSH_EMBED_HOST__ ?? window.parent
  if (host.__DSH_EMBEDDED__ !== true) return
  const workspace = host.__WANGH_WORKSPACE__
  if (typeof workspace !== 'object' || workspace === null) return
  const current = workspace as Record<string, unknown>
  if (current.sessionId !== sessionId
    || typeof current.chatId !== 'string'
    || current.chatId === '') return
  if (current.chatPath === '/') {
    const next = { ...current, chatPath: `/c/${encodeURIComponent(current.chatId)}` }
    host.__WANGH_WORKSPACE__ = next
    window.dispatchEvent(new CustomEvent('wangh:workspace-bound', { detail: next }))
  }
  const origin = window.location.origin
  parent.postMessage({
    type: DSH_EMBEDDED_PROMPT_ACCEPTED_MESSAGE,
    sessionId,
  }, origin === 'null' ? '*' : origin)
}

/**
 * Whether the shell is running as a WangH-embedded DSH surface.
 * @returns `true` only when the embedding host explicitly enables the mode.
 */
export function dshEmbedded(): boolean {
  return globals().__DSH_EMBEDDED__ === true
}

/**
 * Whether WangH embeds this conversation beside a Library paper or writing project. Such a
 * panel shows no hero headline, brand mark, folder or mode choice; the paper or project, its
 * Library folder and its dedicated prompt are host-owned.
 * @returns `true` only in an embed whose host supplied the paper or project heading.
 */
export function dshEmbeddedLibraryConversation(): boolean {
  const heading = globals().__DSH_CONVERSATION_HEADING__
  return dshEmbedded() && typeof heading === 'string' && heading.trim() !== ''
}

/** Update the existing embedded model projection for the currently visible session. */
export function updateDshEmbeddedModelMetadata(sessionId: string, model: {
  provider: string
  model: string
  name?: string | undefined
  description?: string | undefined
  iconUrl?: string | undefined
  isImageModel?: boolean | undefined
  webToolDefaults?: { readonly search?: boolean; readonly fetch?: boolean } | undefined
}): void {
  const host = globals()
  if (!dshEmbedded() || host.__DSH_SESSION_ID__ !== sessionId) return
  host.__DSH_MODEL_IDENTITY__ = {
    provider: model.provider, model: model.model, name: model.name ?? model.model, isImageModel: model.isImageModel === true,
    webToolDefaults: model.webToolDefaults,
  }
  host.__DSH_MODEL_DESCRIPTION__ = model.description?.trim() || undefined
  const icons = host.__DSH_MODEL_ICON_BY_ID__
  host.__DSH_MODEL_ICON_URL__ = model.iconUrl ?? (typeof icons === 'object' && icons !== null
    ? (icons as Record<string, unknown>)[model.model] : undefined)
  if (typeof window !== 'undefined') window.dispatchEvent(new Event('wangh:model-metadata'))
}

/** Read the current embedded model's advisory Fetch default for one visible Session. */
export function dshEmbeddedWebFetchDefault(sessionId: string): boolean | undefined {
  const host = globals()
  if (!dshEmbedded() || host.__DSH_SESSION_ID__ !== sessionId) return undefined
  const identity = host.__DSH_MODEL_IDENTITY__
  if (typeof identity !== 'object' || identity === null) return undefined
  const defaults: unknown = Reflect.get(identity, 'webToolDefaults')
  if (typeof defaults !== 'object' || defaults === null) return undefined
  const fetch: unknown = Reflect.get(defaults, 'fetch')
  return typeof fetch === 'boolean' ? fetch : undefined
}
