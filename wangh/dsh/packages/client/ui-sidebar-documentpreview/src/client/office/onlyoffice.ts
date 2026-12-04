/** Signed ONLYOFFICE configuration and the standard browser editor lifecycle. */
import { randomUUID } from '@deepseek-ai/dsh-util-crypto'
import type { SessionFile } from '../rpc.ts'
import type { OfficePreviewKey } from './locales.ts'

/** Editor callbacks belong to one document-body lifetime. */
export interface OfficeEditorEvents {
  readonly ready: (version: string) => void
  readonly failed: (message: string) => void
  readonly saved?: (version: string) => void
  readonly notice?: (message: string | undefined) => void
}

/** Mount the standard editor; abort destroys its iframe and ignores late work. */
export type MountOfficeEditor = (
  element: HTMLElement,
  file: SessionFile,
  signal: AbortSignal,
  events: OfficeEditorEvents,
) => Promise<void>

/** The signed configuration contains no document-server secret. */
interface OfficeConfiguration {
  readonly documentServerUrl: string
  readonly version: string
  readonly statusUrl: string
  readonly config: Record<string, unknown> & {
    readonly token: string
    readonly document: { readonly key: string }
    readonly editorConfig: { readonly mode: 'edit' | 'view' }
  }
}

interface DocsApi {
  readonly DocEditor: new (id: string, config: Record<string, unknown>) => { destroyEditor: () => void }
}

/** A localized configuration failure that can be shown without internal diagnostics. */
export class OfficeEditorError extends Error {}

/** @param path - workspace file path. @returns whether the standard editor supports this original format. */
export function onlyOfficePath(path: string): boolean {
  return /\.(docx|pptx)$/iu.test(path)
}

/**
 * Bind configuration requests to the current embedded chat and account.
 * @param t - Office-owned localized failures.
 * @returns an editor mount callback for the embedded workspace, or no callback on other hosts.
 */
export function onlyOfficeEditor(t: (key: OfficePreviewKey) => string): { mountOfficeEditor?: MountOfficeEditor } {
  const host = globalThis as {
    __DSH_EMBEDDED__?: boolean
    __DSH_READ_ONLY__?: boolean
    __DSH_STORAGE_NAMESPACE__?: string
  }
  if (host.__DSH_EMBEDDED__ !== true) return {}
  const base = new URL(document.baseURI)
  const account = host.__DSH_STORAGE_NAMESPACE__
  const mode = host.__DSH_READ_ONLY__ === true ? 'view' : 'edit'
  const current = (): boolean => document.baseURI === base.href && host.__DSH_STORAGE_NAMESPACE__ === account
  return { mountOfficeEditor: async (element, file, signal, events) => {
    signal.throwIfAborted()
    if (!current()) throw new OfficeEditorError(t('editorFailed'))
    const response = await fetch(new URL('_wangh/workspace/office/config', base), {
      method: 'POST', credentials: 'same-origin', signal,
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ path: file.path, sessionId: file.sessionId, mode }),
    })
    if (!response.ok) {
      throw new OfficeEditorError(t(response.status === 503 ? 'editorUnavailable'
        : response.status === 409 ? 'editorConflict' : response.status === 403 ? 'editorDenied' : 'editorFailed'))
    }
    signal.throwIfAborted()
    const configuration = officeConfiguration(await response.json())
    const server = new URL(configuration.documentServerUrl, base)
    if (server.origin !== base.origin || !current()) throw new OfficeEditorError(t('editorFailed'))
    const api = await loadDocsApi(new URL(`${server.pathname.replace(/\/$/u, '')}/web-apps/apps/api/documents/api.js`, server).href)
    signal.throwIfAborted()
    if (!current()) throw new OfficeEditorError(t('editorFailed'))
    const placeholder = document.createElement('div')
    placeholder.id = `onlyoffice-${randomUUID()}`
    element.replaceChildren(placeholder)
    let editor: { destroyEditor: () => void } | undefined
    let timer: ReturnType<typeof setTimeout> | undefined
    let checking = false
    let version = configuration.version
    const statusUrl = new URL(configuration.statusUrl, base)
    if (statusUrl.origin !== base.origin) throw new OfficeEditorError(t('editorFailed'))
    const checkStatus = async (): Promise<void> => {
      if (signal.aborted || !current() || checking || configuration.config.editorConfig.mode !== 'edit') return
      clearTimeout(timer)
      checking = true
      try {
        const response = await fetch(statusUrl, { credentials: 'same-origin', signal })
        if (!response.ok) throw new Error('Office save status is unavailable')
        const status = officeStatus(await response.json())
        if (signal.aborted || !current()) return
        if (status.status === 'saved') {
          if (status.version !== version) { version = status.version; events.saved?.(version) }
          events.notice?.(undefined)
        } else if (status.status === 'conflict') events.notice?.(t('editorConflict'))
        else if (status.status === 'error') events.notice?.(t('editorSaveFailed'))
      } catch (_error) {
        if (!signal.aborted && current()) events.notice?.(t('editorSaveFailed'))
      } finally {
        checking = false
        if (!signal.aborted && current()) timer = setTimeout(() => { void checkStatus() }, 2000)
      }
    }
    const dispose = (): void => {
      clearTimeout(timer)
      editor?.destroyEditor()
      element.replaceChildren()
    }
    signal.addEventListener('abort', dispose, { once: true })
    try {
      editor = new api.DocEditor(placeholder.id, {
        ...configuration.config,
        width: '100%', height: '100%',
        events: {
          onDocumentReady: () => { if (!signal.aborted && current()) events.ready(configuration.version) },
          onError: () => { if (!signal.aborted && current()) events.failed(t('editorFailed')) },
          onDocumentStateChange: (event: { data: boolean }) => { if (event.data === false) void checkStatus() },
        },
      })
      if (signal.aborted) dispose()
      else if (configuration.config.editorConfig.mode === 'edit') timer = setTimeout(() => { void checkStatus() }, 2000)
    } catch (error) {
      signal.removeEventListener('abort', dispose)
      element.replaceChildren()
      throw error
    }
  } }
}

function officeConfiguration(value: unknown): OfficeConfiguration {
  if (typeof value !== 'object' || value === null || !('documentServerUrl' in value)
    || typeof value.documentServerUrl !== 'string' || !('version' in value) || typeof value.version !== 'string'
    || !('statusUrl' in value) || typeof value.statusUrl !== 'string'
    || !('config' in value) || typeof value.config !== 'object' || value.config === null
    || !('token' in value.config) || typeof value.config.token !== 'string'
    || !('document' in value.config) || typeof value.config.document !== 'object' || value.config.document === null
    || !('key' in value.config.document) || typeof value.config.document.key !== 'string'
    || !('editorConfig' in value.config) || typeof value.config.editorConfig !== 'object' || value.config.editorConfig === null
    || !('mode' in value.config.editorConfig) || !['edit', 'view'].includes(String(value.config.editorConfig.mode))) {
    throw new Error('Invalid Office editor configuration')
  }
  return value as OfficeConfiguration
}

function officeStatus(value: unknown): { readonly status: 'editing' | 'saved' | 'closed' | 'conflict' | 'error'; readonly version: string } {
  if (typeof value !== 'object' || value === null || !('status' in value)
    || !['editing', 'saved', 'closed', 'conflict', 'error'].includes(String(value.status))
    || !('version' in value) || typeof value.version !== 'string') throw new Error('Invalid Office save status')
  return value as { status: 'editing' | 'saved' | 'closed' | 'conflict' | 'error'; version: string }
}

function loadDocsApi(source: string): Promise<DocsApi> {
  const host = window as Window & { DocsAPI?: DocsApi }
  const previous = Array.from(document.scripts).find(script => script.dataset.onlyofficeApi === source)
  if (previous !== undefined && host.DocsAPI !== undefined) return Promise.resolve(host.DocsAPI)
  return new Promise((resolve, reject) => {
    const script = previous ?? document.createElement('script')
    const loaded = (): void => {
      script.removeEventListener('error', failed)
      if (host.DocsAPI === undefined) { script.remove(); reject(new Error('Office editor API is unavailable')) }
      else resolve(host.DocsAPI)
    }
    const failed = (): void => {
      script.removeEventListener('load', loaded)
      script.remove()
      reject(new Error('Office editor API could not be loaded'))
    }
    script.addEventListener('load', loaded, { once: true })
    script.addEventListener('error', failed, { once: true })
    if (previous === undefined) {
      script.dataset.onlyofficeApi = source
      script.src = source
      document.head.append(script)
    }
  })
}
