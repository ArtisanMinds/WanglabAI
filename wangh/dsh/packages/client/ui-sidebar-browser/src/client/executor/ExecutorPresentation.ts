/** Same-origin Executor Browser view presentation for the Web carrier. */
import type { BrowserTarget } from '../browser/url.ts'
import type { BrowserPresentation } from '../view/BrowserPresentation.ts'
import css from '../view/Browser.module.css'

// The view URL is same-origin with WebUI. Keep an opaque iframe origin so a
// remote page cannot read the host DOM or its storage.
const SANDBOX = 'allow-scripts allow-forms allow-popups allow-popups-to-escape-sandbox'

interface DocumentRequest { readonly target: BrowserTarget; readonly revision: number; readonly sandboxed: boolean }
interface ExecutorSession { readonly id: string; readonly viewPath: string }

/**
 * Reuses one Executor Browser session for a tab's controlled navigation and
 * attaches its capability-scoped view to the existing Browser viewport.
 */
export class ExecutorPresentation implements BrowserPresentation {
  private host: HTMLElement | undefined
  private iframe: HTMLIFrameElement | undefined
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

  constructor(private readonly events: { readonly loaded: (revision: number) => void; readonly failed: (revision: number) => void; readonly remounted: () => void }) {
    const value = (globalThis as { __DSH_BASE_PATH__?: unknown }).__DSH_BASE_PATH__
    if (typeof value !== 'string' || value.length === 0) throw new Error('Executor Browser is unavailable')
    this.apiRoot = `${value.replace(/\/$/, '')}/_wangh/browser`
    window.addEventListener('pagehide', this.onPageHide)
  }

  mount(viewportId: string): () => void {
    const host = document.getElementById(viewportId)
    if (host === null) throw new Error('executor Browser presentation: viewport is not mounted')
    this.host = host
    this.iframe?.remove()
    this.iframe = undefined
    if (this.rendered) this.events.remounted()
    else if (this.request !== undefined) this.render(this.request)
    return () => { if (this.host === host) { this.iframe?.remove(); this.iframe = undefined; this.host = undefined } }
  }

  show(request: DocumentRequest): void {
    this.request = request
    const generation = ++this.generation
    this.pending = this.pending.then(async () => { await this.prepare(request, generation) })
  }

  dispose(): void {
    window.removeEventListener('pagehide', this.onPageHide)
    this.disposed = true
    this.iframe?.remove()
    this.iframe = undefined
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
      const value = await response.json() as Partial<ExecutorSession>
      if (typeof value.id !== 'string' || typeof value.viewPath !== 'string') throw new Error('Invalid Executor Browser session response')
      if (this.disposed) {
        if (old === undefined) this.close(value.id)
        return
      }
      this.current = { id: value.id, viewPath: value.viewPath }
      if (generation === this.generation) this.render(request, this.current.viewPath)
    } catch {
      if (!this.disposed && generation === this.generation) this.events.failed(request.revision)
    }
  }

  private render(request: DocumentRequest, viewPath?: string): void {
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
    iframe.addEventListener('load', () => { if (this.iframe === iframe) this.events.loaded(request.revision) })
    iframe.addEventListener('error', () => { if (this.iframe === iframe) this.events.failed(request.revision) })
    this.iframe = iframe
    this.rendered = true
    host.append(iframe)
  }
}
