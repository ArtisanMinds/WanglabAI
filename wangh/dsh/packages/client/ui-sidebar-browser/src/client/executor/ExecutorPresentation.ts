/** Same-origin Executor Browser view presentation for the Web carrier. */
import { parseBrowserAddress, type BrowserTarget } from '../browser/url.ts'
import type { BrowserFrameState } from '../browser/BrowserFrame.ts'
import type { BrowserPresentation } from '../view/BrowserPresentation.ts'
import css from '../view/Browser.module.css'
import { ChromeStream } from './ChromeStream.ts'

// The view URL is same-origin with WebUI. Keep an opaque iframe origin so a
// remote page cannot read the host DOM or its storage.
const SANDBOX = 'allow-scripts allow-forms allow-popups allow-popups-to-escape-sandbox'

interface DocumentRequest { readonly target: BrowserTarget; readonly revision: number; readonly sandboxed: boolean }
interface ExecutorSession { readonly id: string; readonly viewPath: string; readonly mode: 'chrome' | 'proxy' }

/**
 * Reuses one Executor Browser session for a tab's controlled navigation and
 * attaches its capability-scoped view to the existing Browser viewport.
 */
export class ExecutorPresentation implements BrowserPresentation {
  private host: HTMLElement | undefined
  private iframe: HTMLIFrameElement | undefined
  private chrome: ChromeStream | undefined
  private visible = false
  private chromeTarget: BrowserTarget | undefined
  private switching = false
  private request: DocumentRequest | undefined
  private current: ExecutorSession | undefined
  private generation = 0
  private disposed = false
  private rendered = false
  private pending = Promise.resolve()
  private readonly apiRoot: string
  private readonly onPageHide = (event: PageTransitionEvent) => {
    if (!event.persisted) this.dispose()
  }

  constructor(private readonly events: {
    readonly loaded: (revision: number) => void
    readonly failed: (revision: number) => void
    readonly remounted: () => void
    readonly mode?: (mode: BrowserFrameState['mode'], target?: BrowserTarget) => void
    readonly chrome?: (target: BrowserTarget | undefined, canGoBack: boolean, canGoForward: boolean, error?: string) => void
  }) {
    const value = (globalThis as { __DSH_BASE_PATH__?: unknown }).__DSH_BASE_PATH__
    if (typeof value !== 'string' || value.length === 0) throw new Error('Executor Browser is unavailable')
    this.apiRoot = `${value.replace(/\/$/, '')}/_wangh/browser`
    window.addEventListener('pagehide', this.onPageHide)
  }

  mount(viewportId: string): () => void {
    const host = document.getElementById(viewportId)
    if (host === null) throw new Error('executor Browser presentation: viewport is not mounted')
    this.clearSurface()
    this.host = host
    if (!this.switching) {
      if (this.current?.mode === 'chrome') this.renderChrome(this.current.viewPath)
      else if (this.rendered) this.events.remounted()
      else if (this.request !== undefined) this.render(this.request)
    }
    return () => { if (this.host === host) { this.clearSurface(); this.host = undefined } }
  }

  show(request: DocumentRequest): void {
    if (this.switching) return
    this.request = request
    const generation = ++this.generation
    this.pending = this.pending.then(async () => { await this.prepare(request, generation) })
  }

  setVisible(visible: boolean): void {
    this.visible = visible
    if (!this.switching) this.chrome?.setVisible(visible)
  }

  chromeCommand(command: 'back' | 'forward' | 'reload' | 'navigate', target?: BrowserTarget): void {
    this.chrome?.command(command, target === undefined ? {} : { url: target.url })
  }

  setMode(mode: 'proxy' | 'chrome'): void {
    if (this.current === undefined || this.request === undefined || this.switching || this.disposed) return
    this.switching = true
    if (mode === 'proxy') this.chrome?.setVisible(false)
    this.events.mode?.('switching')
    this.pending = this.pending.then(async () => {
      const session = this.current
      const request = this.request
      if (this.disposed || session === undefined || request === undefined) return
      let expired = false
      try {
        const response = await fetch(`${this.apiRoot}/sessions/${encodeURIComponent(session.id)}`, {
          method: 'PATCH', credentials: 'same-origin', headers: { 'Content-Type': 'application/json', Accept: 'application/json' },
          body: JSON.stringify({ mode }),
        })
        const value = await response.json() as Partial<ExecutorSession> & { readonly detail?: string }
        expired = response.status === 404 && (value.detail === 'Browser session not found' || value.detail === 'Browser session expired')
        if (!response.ok || value.mode !== mode || value.id !== session.id || typeof value.viewPath !== 'string') throw new Error('Browser unavailable')
        if (this.disposed) return
        this.current = { ...session, mode, viewPath: value.viewPath }
        this.clearSurface()
        this.events.mode?.(mode, mode === 'proxy' ? this.chromeTarget : undefined)
        if (mode === 'chrome') this.renderChrome(value.viewPath)
        else this.render(request, value.viewPath, false)
      } catch {
        if (this.disposed) return
        if (expired) {
          this.current = undefined
          this.clearSurface()
          this.events.mode?.('proxy', this.chromeTarget)
          this.switching = false
          this.events.remounted()
        } else if (session.mode === 'chrome') {
          this.events.mode?.('chrome')
          this.events.chrome?.(this.chromeTarget, false, false, 'Chrome is temporarily unavailable')
        } else {
          this.events.mode?.('proxy')
          this.render(request, session.viewPath, false)
          this.events.failed(request.revision)
        }
      } finally {
        this.switching = false
      }
    })
  }

  dispose(): void {
    window.removeEventListener('pagehide', this.onPageHide)
    this.disposed = true
    this.clearSurface()
    this.host = undefined
    const session = this.current
    this.current = undefined
    if (session !== undefined) this.close(session.id)
  }

  private close(id: string): void {
    void fetch(`${this.apiRoot}/sessions/${encodeURIComponent(id)}`, {
      method: 'DELETE', credentials: 'same-origin', keepalive: true,
    }).catch(() => {})
  }

  private async prepare(request: DocumentRequest, generation: number): Promise<void> {
    if (this.disposed || generation !== this.generation) return
    let response: Response | undefined
    try {
      let old = this.current
      const options: RequestInit = {
        credentials: 'same-origin', headers: { 'Content-Type': 'application/json', Accept: 'application/json' },
        body: JSON.stringify({ url: request.target.url }),
      }
      if (old !== undefined) {
        response = await fetch(`${this.apiRoot}/sessions/${encodeURIComponent(old.id)}`, { ...options, method: 'PATCH' })
        if (response.status === 404) {
          const { detail } = await response.json()
          if (detail !== 'Browser session not found' && detail !== 'Browser session expired') throw new Error('Browser unavailable')
          this.current = old = undefined
          if (this.disposed || generation !== this.generation) return
        }
      }
      if (old === undefined) {
        response = await fetch(`${this.apiRoot}/sessions`, { ...options, method: 'POST' })
      }
      if (!response?.ok) throw new Error(`Browser session request failed (${response?.status})`)
      const value = await response.json() as Partial<ExecutorSession> & { readonly chrome_available?: boolean }
      if (typeof value.id !== 'string' || typeof value.viewPath !== 'string') throw new Error('Invalid Executor Browser session response')
      if (this.disposed) {
        if (old === undefined) this.close(value.id)
        return
      }
      this.current = { id: value.id, viewPath: value.viewPath, mode: value.mode ?? 'proxy' }
      if (generation === this.generation) {
        if (value.mode === 'chrome') {
          this.clearSurface()
          this.events.mode?.('chrome')
          this.renderChrome(value.viewPath)
        } else {
          if (!this.switching) this.events.mode?.(value.chrome_available === true ? 'proxy' : undefined)
          this.render(request, value.viewPath)
        }
      }
    } catch {
      if (!this.disposed && generation === this.generation) this.events.failed(request.revision)
    }
  }

  private clearSurface(): void {
    this.iframe?.remove()
    this.iframe = undefined
    this.chrome?.dispose()
    this.chrome = undefined
  }

  private renderChrome(path: string): void {
    if (this.host === undefined || this.disposed) return
    this.chrome?.dispose()
    this.chrome = new ChromeStream(this.host, path, this.visible, state => {
      const parsed = parseBrowserAddress(state.url, window.location.origin)
      this.chromeTarget = parsed.ok ? { ...parsed.target, title: state.title.trim().slice(0, 512) || parsed.target.title } : undefined
      this.events.chrome?.(this.chromeTarget, state.canGoBack, state.canGoForward, state.error)
    }, () => { this.events.chrome?.(this.chromeTarget, false, false, 'Chrome display connection failed') })
  }

  private render(request: DocumentRequest, viewPath?: string, reportLoad = true): void {
    const host = this.host
    if (host === undefined || this.disposed) return
    const src = viewPath ?? this.current?.viewPath
    if (src === undefined) return
    this.iframe?.remove()
    const iframe = document.createElement('iframe')
    iframe.className = css.frame as string
    iframe.src = src
    iframe.title = request.target.title
    iframe.referrerPolicy = 'no-referrer'
    iframe.dataset.sidebarBrowserFrame = 'iframe'
    iframe.setAttribute('sandbox', SANDBOX)
    if (reportLoad) iframe.addEventListener('load', () => { if (this.iframe === iframe) this.events.loaded(request.revision) })
    iframe.addEventListener('error', () => { if (this.iframe === iframe) this.events.failed(request.revision) })
    this.iframe = iframe
    this.rendered = true
    host.append(iframe)
  }
}
