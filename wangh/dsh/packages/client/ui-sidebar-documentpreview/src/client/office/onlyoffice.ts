/** Signed ONLYOFFICE configuration and the standard browser editor lifecycle. */
import { randomUUID } from '@deepseek-ai/dsh-util-crypto'
import type { SessionFile } from '../rpc.ts'
import { workspaceWriter } from '../document/workspace-writer.ts'
import type { OfficePreviewKey } from './locales.ts'

/** Editor callbacks belong to one document-body lifetime. */
export interface OfficeEditorEvents {
  readonly ready: (version: string) => void
  readonly failed: (message: string) => void
  readonly saved?: (version: string) => void
  readonly reload?: () => void
  readonly conflict?: (keepDraft: () => void) => void
  readonly beforeClose?: (close: () => boolean | Promise<boolean>, beforeRefresh: () => boolean) => void
  readonly saving?: (saving: boolean) => void
  readonly notice?: (message: string | undefined) => void
  /** Editing stays modified until a newer version is confirmed in the original workspace file. */
  readonly modified?: (modified: boolean) => void
}

/** Mount the standard editor; abort destroys its iframe and ignores late work. */
export type MountOfficeEditor = (
  element: HTMLElement,
  file: SessionFile,
  signal: AbortSignal,
  events: OfficeEditorEvents,
  language?: string,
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

interface DocEditor {
  destroyEditor(): void
  downloadAs(format: string): void
}

interface DocsApi {
  readonly DocEditor: new (id: string, config: Record<string, unknown>) => DocEditor
}

/** A localized configuration failure that can be shown without internal diagnostics. */
export class OfficeEditorError extends Error {}

/** @param path - workspace file path. @returns whether the standard editor supports this original format. */
export function onlyOfficePath(path: string): boolean {
  return /\.(docx?|pptx?)$/iu.test(path)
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
    __DSH_ONLYOFFICE_PUBLIC_URL__?: string
    __DSH_WORKSPACE_ROOT__?: string
  }
  if (host.__DSH_EMBEDDED__ !== true) return {}
  const pending = new Map<string, { controller: AbortController; readers: Set<AbortSignal>; promise: Promise<OfficeConfiguration> }>()
  const configurationFor = async (file: SessionFile, signal: AbortSignal, base: URL, account: string | undefined,
    workspace: string | undefined, mode: 'edit' | 'view', language?: string): Promise<OfficeConfiguration> => {
    const body = JSON.stringify({ path: file.path, sessionId: file.sessionId, mode, language })
    const key = JSON.stringify([base.href, account, workspace, body])
    let entry = pending.get(key)
    if (entry === undefined || entry.controller.signal.aborted) {
      const controller = new AbortController()
      const promise = (async () => {
        const response = await fetch(new URL('_wangh/workspace/office/config', base), {
          method: 'POST', credentials: 'same-origin', signal: controller.signal,
          headers: { 'Content-Type': 'application/json' }, body,
        })
        if (!response.ok) {
          throw new OfficeEditorError(t(response.status === 503 ? 'editorUnavailable'
            : response.status === 409 ? 'changed' : response.status === 403 ? 'editorDenied' : 'editorFailed'))
        }
        return officeConfiguration(await response.json())
      })()
      entry = { controller, readers: new Set(), promise }
      pending.set(key, entry)
    }
    const shared = entry
    shared.readers.add(signal)
    const release = (): void => {
      shared.readers.delete(signal)
      if (shared.readers.size === 0) {
        shared.controller.abort()
        if (pending.get(key) === shared) pending.delete(key)
      }
    }
    signal.addEventListener('abort', release, { once: true })
    try {
      const configuration = await shared.promise
      signal.throwIfAborted()
      return configuration
    } finally {
      signal.removeEventListener('abort', release)
      release()
    }
  }
  return { mountOfficeEditor: async (element, file, signal, events, language = t('language')) => {
    signal.throwIfAborted()
    // The embedded Client remains resident across chats. Capture each open's
    // scope here, while keeping this injected callback stable across renders.
    const base = new URL(document.baseURI)
    const account = host.__DSH_STORAGE_NAMESPACE__
    const workspace = host.__DSH_WORKSPACE_ROOT__
    const mode = host.__DSH_READ_ONLY__ === true ? 'view' : 'edit'
    const current = (): boolean => host.__DSH_EMBEDDED__ === true
      && document.baseURI === base.href && host.__DSH_STORAGE_NAMESPACE__ === account
      && host.__DSH_WORKSPACE_ROOT__ === workspace
      && (host.__DSH_READ_ONLY__ === true ? 'view' : 'edit') === mode
    if (!current()) throw new OfficeEditorError(t('editorFailed'))
    try {
      // The bootstrap supplies only a public URL. Start the standard API beside
      // the signed config request when the user opens this Office document.
      const publicUrl = host.__DSH_ONLYOFFICE_PUBLIC_URL__
      const script = publicUrl === undefined ? undefined : docsApiSource(publicUrl, base)
      const [configuration, preloaded] = await Promise.all([
        configurationFor(file, signal, base, account, workspace, mode, language),
        script === undefined ? undefined : loadDocsApi(script),
      ])
      signal.throwIfAborted()
      const source = docsApiSource(configuration.documentServerUrl, base)
      if (!current()) throw new OfficeEditorError(t('editorFailed'))
      const api = source === script && preloaded !== undefined ? preloaded : await loadDocsApi(source)
      signal.throwIfAborted()
      if (!current()) throw new OfficeEditorError(t('editorFailed'))
      const placeholder = document.createElement('div')
      placeholder.id = `onlyoffice-${randomUUID()}`
      const container = document.createElement('div')
      container.style.width = '100%'
      container.style.height = '100%'
      container.append(placeholder)
      element.replaceChildren(container)
      let editor: DocEditor | undefined
      let timer: ReturnType<typeof setTimeout> | undefined
      let checking = false
      let ready = false
      let stopped: false | 'closed' | 'conflict' | 'editor' | 'save' = false
      let modified = false
      let modifiedVersion: string | undefined
      let version = configuration.version
      const { saveBytes } = workspaceWriter(() => t('editorSaveFailed'))
      let exporting: string | undefined
      let exportTimer: ReturnType<typeof setTimeout> | undefined
      const fileType = /\.docx?$/iu.test(file.path) ? 'docx' : 'pptx'
      let close: { resolve: (saved: boolean) => void; timeout: ReturnType<typeof setTimeout> } | undefined
      const nativeEditor = () => {
        const window = container.querySelector('iframe')?.contentWindow as
          (Window & { Asc?: { editor?: { asc_Save(): void; isDocumentModified(): boolean } } }) | null
        return window?.Asc?.editor
      }
      const finishClose = (saved: boolean): void => {
        if (!close) return
        clearTimeout(close.timeout)
        close.resolve(saved)
        close = undefined
        events.saving?.(false)
      }
      const statusUrl = new URL(configuration.statusUrl, base)
      if (statusUrl.origin !== base.origin) throw new OfficeEditorError(t('editorFailed'))
      const checkStatus = async (): Promise<void> => {
        if (signal.aborted || !current() || !ready || stopped || checking || configuration.config.editorConfig.mode !== 'edit') return
        clearTimeout(timer)
        checking = true
        let response: Response | undefined
        try {
          response = await fetch(statusUrl, { credentials: 'same-origin', signal })
          if (!response.ok) throw new Error('Office save status is unavailable')
          const status = officeStatus(await response.json())
          if (signal.aborted || !current() || stopped) return
          if (status.status === 'saved') {
            if (status.version !== version) {
              version = status.version
              events.saved?.(version)
            }
            if (!modified && !nativeEditor()?.isDocumentModified() && modifiedVersion !== undefined && version !== modifiedVersion) {
              modifiedVersion = undefined
              events.modified?.(false)
              finishClose(true)
            }
            events.notice?.(undefined)
          } else if (status.status === 'conflict') {
            stopped = 'conflict'
            finishClose(false)
            if (!modified && modifiedVersion === undefined && !nativeEditor()?.isDocumentModified() && events.reload) events.reload()
            else {
              modifiedVersion ??= version
              events.modified?.(true)
              events.notice?.(t('editorConflict'))
              const baseline = status.currentVersion
              if (baseline && saveBytes) events.conflict?.(() => {
                if (signal.aborted || !current() || exporting || !editor) return
                exporting = baseline
                events.saving?.(true)
                exportTimer = setTimeout(() => {
                  exporting = undefined
                  events.saving?.(false)
                  events.notice?.(t('editorSaveFailed'))
                }, 60_000)
                editor.downloadAs(fileType)
              })
            }
          } else if (status.status === 'error' || status.status === 'closed') {
            stopped = status.status === 'closed' ? 'closed' : 'save'
            if (close || status.status === 'error') events.notice?.(t('editorSaveFailed'))
            finishClose(false)
          }
        } catch {
          if (signal.aborted || !current() || stopped) return
          if (response && response.status < 500) stopped = 'save'
          if (close || stopped) events.notice?.(t('editorSaveFailed'))
          finishClose(false)
        } finally {
          checking = false
          if (!signal.aborted && current() && !stopped) timer = setTimeout(() => { void checkStatus() }, 2000)
        }
      }
      const dispose = (): void => {
        clearTimeout(timer)
        clearTimeout(exportTimer)
        exporting = undefined
        finishClose(false)
        editor?.destroyEditor()
        container.remove()
      }
      signal.addEventListener('abort', dispose, { once: true })
      try {
        editor = new api.DocEditor(placeholder.id, {
          ...configuration.config,
          width: '100%', height: '100%',
          events: {
            onDownloadAs: async (event: { data: { url: string; fileType: string } }) => {
              const baseline = exporting
              if (!baseline || signal.aborted || !current() || !saveBytes) return
              clearTimeout(exportTimer)
              try {
                const url = new URL(event.data.url, base)
                if (url.origin !== base.origin || event.data.fileType.toLowerCase() !== fileType) throw new Error(t('editorSaveFailed'))
                const response = await fetch(url, { credentials: 'same-origin', signal })
                if (!response.ok) throw new Error(t('editorSaveFailed'))
                const bytes = new Uint8Array(await response.arrayBuffer())
                if (signal.aborted || !current()) return
                await saveBytes(file.path, bytes, baseline, signal, response.headers.get('Content-Type') ?? 'application/octet-stream')
                if (!signal.aborted && current()) events.reload?.()
              } catch (error) {
                if (signal.aborted || !current()) return
                if (error instanceof Error && error.message === 'conflict') {
                  stopped = false
                  void checkStatus()
                } else events.notice?.(t('editorSaveFailed'))
              } finally {
                exporting = undefined
                if (!signal.aborted && current()) events.saving?.(false)
              }
            },
            onDocumentReady: () => {
              if (signal.aborted || !current() || stopped || ready) return
              ready = true
              if (configuration.config.editorConfig.mode === 'edit') events.beforeClose?.(() => {
                const sdk = nativeEditor()
                if (!modified && modifiedVersion === undefined && !sdk?.isDocumentModified()) return true
                if (stopped === 'save') stopped = false
                if (close || stopped) return false
                if (!sdk) { events.notice?.(t('editorSaveFailed')); return false }
                modifiedVersion ??= version
                const pending = new Promise<boolean>(resolve => {
                  close = { resolve, timeout: setTimeout(() => {
                    events.notice?.(t('editorSaveFailed'))
                    finishClose(false)
                  }, 60_000) }
                })
                events.saving?.(true)
                try {
                  sdk.asc_Save()
                  void checkStatus()
                } catch {
                  events.notice?.(t('editorSaveFailed'))
                  finishClose(false)
                }
                return pending
              }, () => {
                if (exporting || close) return false
                if (!modified && modifiedVersion === undefined && !nativeEditor()?.isDocumentModified()) return true
                return typeof window.confirm === 'function' ? window.confirm(t('refreshUnsavedConfirm')) : false
              })
              events.ready(configuration.version)
              void checkStatus()
            },
            onError: () => {
              stopped = 'editor'
              clearTimeout(timer)
              finishClose(false)
              if (!signal.aborted && current()) events.failed(t('editorFailed'))
            },
            onDocumentStateChange: (event: { data: boolean }) => {
              if (signal.aborted || !current() || (stopped && stopped !== 'save')) return
              modified = event.data
              if (modified) { modifiedVersion = version; events.modified?.(true) }
              else void checkStatus()
            },
          },
        })
        if (signal.aborted) dispose()
      } catch (error) {
        signal.removeEventListener('abort', dispose)
        container.remove()
        throw error
      }
    } catch (error) {
      // A late result belongs to its original chat, including load failures.
      if (current()) throw error
    }
  } }
}

/** Idle cache warm-up of the standard editor, started at most once per page. */
export interface OfficeWarmUp {
  /** A mixed directory warms only the shared editor resources. */
  readonly schedule: (format?: 'docx' | 'pptx') => void
  readonly dispose: () => void
}

/**
 * Use the versioned ONLYOFFICE preload.html assets without running its hidden Word editor.
 * @returns One idle warm-up scoped to the embedded Files panel.
 */
export function onlyOfficeWarmUp(): OfficeWarmUp {
  const host = globalThis as { __DSH_EMBEDDED__?: boolean; __DSH_ONLYOFFICE_PUBLIC_URL__?: string }
  const controller = new AbortController()
  const links: HTMLLinkElement[] = []
  let started = false
  let cancel: (() => void) | undefined
  const warm = async (publicUrl: string, format?: 'docx' | 'pptx'): Promise<void> => {
    const source = docsApiSource(publicUrl, new URL(document.baseURI))
    // Follow the document server's current version redirect without pinning its build hash.
    const [page] = await Promise.all([
      fetch(new URL('preload.html', source), { method: 'HEAD', mode: 'same-origin', signal: controller.signal }),
      loadDocsApi(source),
    ])
    if (controller.signal.aborted || !page.ok || new URL(page.url).origin !== new URL(source).origin) return
    const preload = (path: string, as: string): void => {
      const link = document.createElement('link')
      link.rel = 'preload'
      link.as = as
      link.href = new URL(path, page.url).href
      if (as === 'fetch') link.crossOrigin = 'anonymous'
      document.head.append(link)
      links.push(link)
    }
    preload('../../../vendor/requirejs/require.js', 'script')
    preload('../../../../sdkjs/common/AllFonts.js', 'script')
    preload('../../../../sdkjs/common/libfont/engine/fonts.wasm', 'fetch')
    if (format === undefined) return
    const editor = format === 'pptx' ? 'presentationeditor' : 'documenteditor'
    const sdk = format === 'pptx' ? 'slide' : 'word'
    preload(`../../${editor}/main/app.js`, 'script')
    preload(`../../${editor}/main/resources/css/app.css`, 'style')
    preload(`../../../../sdkjs/${sdk}/sdk-all-min.js`, 'script')
    preload(`../../../../sdkjs/${sdk}/sdk-all.js`, 'script')
  }
  return {
    schedule: format => {
      const publicUrl = host.__DSH_ONLYOFFICE_PUBLIC_URL__
      if (started || controller.signal.aborted || host.__DSH_EMBEDDED__ !== true || publicUrl === undefined) return
      started = true
      cancel = whenIdle(() => {
        cancel = undefined
        warm(publicUrl, format).catch(() => {
          // The editor retries through its normal open path.
        })
      })
    },
    dispose: () => {
      controller.abort()
      cancel?.()
      for (const link of links) link.remove()
    },
  }
}

/** Schedule work for an idle period, or soon where the browser offers none. */
function whenIdle(work: () => void): () => void {
  if (typeof requestIdleCallback === 'function') {
    const handle = requestIdleCallback(work, { timeout: 2000 })
    return () => { cancelIdleCallback(handle) }
  }
  const handle = setTimeout(work, 16)
  return () => { clearTimeout(handle) }
}

function docsApiSource(publicUrl: string, base: URL): string {
  const server = new URL(publicUrl, base)
  if (server.origin !== base.origin || server.username || server.password || server.search || server.hash) {
    throw new Error('Office editor must use the current origin')
  }
  const source = new URL(`${server.pathname.replace(/\/$/u, '')}/web-apps/apps/api/documents/api.js`, server)
  const version = new URL(document.URL).searchParams.get('v')
  if (version) source.searchParams.set('v', version)
  return source.href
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

function officeStatus(value: unknown): { readonly status: 'editing' | 'saved' | 'closed' | 'conflict' | 'error'; readonly version: string; readonly currentVersion?: string } {
  if (typeof value !== 'object' || value === null || !('status' in value)
    || !['editing', 'saved', 'closed', 'conflict', 'error'].includes(String(value.status))
    || !('version' in value) || typeof value.version !== 'string') throw new Error('Invalid Office save status')
  return value as { status: 'editing' | 'saved' | 'closed' | 'conflict' | 'error'; version: string; currentVersion?: string }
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
