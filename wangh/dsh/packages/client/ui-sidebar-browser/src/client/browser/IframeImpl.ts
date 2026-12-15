/** Iframe navigation provider with bounded application-known history. */
import { createSnapshotStore, type SnapshotStore } from '@deepseek-ai/dsh-client-store'
import type { BrowserPresentation } from '../view/BrowserPresentation.ts'
import { emptyBrowserFrame, type BrowserFrame, type BrowserFrameState, type BrowserLoadError, type BrowserSandboxControl } from './BrowserFrame.ts'
import type { BrowserPageOptions } from './BrowserPage.ts'
import { BrowserNavigation } from './BrowserNavigation.ts'
import { browserAddressCheckpoint } from './BrowserPersistence.ts'
import type { BrowserTarget } from './url.ts'

/** Owns iframe navigation; the view reports loads without reading cross-origin content. */
export class IframeImpl implements BrowserFrame {
  readonly sandbox?: BrowserSandboxControl
  private readonly navigation: BrowserNavigation
  private readonly store: SnapshotStore<BrowserFrameState>
  private sandboxed = true
  private error: BrowserLoadError | undefined
  private disposed = false
  private disposal: Promise<void> | undefined
  private mode: BrowserFrameState['mode']
  private chrome: Pick<BrowserFrameState, 'target' | 'canGoBack' | 'canGoForward'> | undefined
  private chromeLoading = false

  /** @param options - initial checkpoint and persistence writer. @param presentation - iframe DOM adapter. */
  constructor(private readonly options: BrowserPageOptions, private readonly presentation: BrowserPresentation & {
    show(value: { readonly target: BrowserTarget; readonly revision: number; readonly sandboxed: boolean }): void
    dispose(): void
    setMode?(mode: 'proxy' | 'chrome'): void
    chromeCommand?(command: 'back' | 'forward' | 'reload' | 'navigate', target?: BrowserTarget): void
  }, sandboxControl = true) {
    if (sandboxControl) this.sandbox = { setEnabled: (enabled) => { this.setSandbox(enabled) } }
    this.navigation = new BrowserNavigation(options.initial)
    this.store = createSnapshotStore({ ...emptyBrowserFrame(), sandboxEnabled: this.sandbox === undefined ? undefined : this.sandboxed })
  }

  setMode(mode: 'proxy' | 'chrome'): void {
    if (this.disposed || this.mode === mode || this.mode === 'switching') return
    this.presentation.setMode?.(mode)
  }

  handleMode(mode: BrowserFrameState['mode'], target?: BrowserTarget): void {
    if (this.disposed || this.mode === mode) return
    this.mode = mode
    this.error = undefined
    if (mode === 'proxy') {
      this.chrome = undefined
      this.chromeLoading = false
      if (target !== undefined) {
        const request = this.navigation.navigate(target)
        this.navigation.frameLoaded(request.revision)
        this.options.persist(this.navigation.snapshot)
      }
    }
    this.store.set(this.snapshot())
  }

  handleChrome(target: BrowserTarget | undefined, canGoBack: boolean, canGoForward: boolean, error?: string): void {
    if (this.disposed || this.mode !== 'chrome') return
    const previous = this.chrome?.target
    this.chrome = { target, canGoBack, canGoForward }
    this.chromeLoading = false
    this.error = error ? { code: undefined, description: error } : undefined
    if (target !== undefined && (previous?.url !== target.url || previous.title !== target.title)) {
      this.options.persist(browserAddressCheckpoint(target, this.navigation.snapshot.request?.revision ?? 0))
    }
    this.store.set(this.snapshot())
  }

  /**
   * Record a controlled load or a later navigation to an unreadable address.
   * @param revision - document generation whose iframe emitted load.
   */
  handleLoaded(revision: number): void {
    if (this.disposed) return
    this.navigation.frameLoaded(revision)
    this.publish()
  }

  /**
   * Publish a failure only for the current document generation.
   * @param revision - document generation whose iframe reported failure.
   */
  handleLoadFailed(revision: number): void {
    if (this.disposed || this.navigation.snapshot.request?.revision !== revision) return
    this.error = { code: undefined, description: undefined }
    this.publish()
  }

  /** @returns immutable navigation state. */
  getSnapshot = (): BrowserFrameState => this.store.getSnapshot()
  /** @param listener - state invalidation. @returns unsubscribe callback. */
  subscribe = (listener: () => void): (() => void) => this.store.subscribe(listener)

  /** @param target - validated address; submitting the current address reloads it. */
  loadUrl(target: BrowserTarget): void {
    if (this.disposed || this.mode === 'switching') return
    if (this.mode === 'chrome') {
      this.chromeLoading = true
      this.error = undefined
      this.presentation.chromeCommand?.(this.chrome?.target?.url === target.url ? 'reload' : 'navigate', target)
      this.store.set(this.snapshot())
      return
    }
    const request = BrowserNavigation.current(this.navigation.snapshot)?.url === target.url
      ? this.navigation.reload() : this.navigation.navigate(target)
    this.load(request)
  }

  /** Move through application-known history while the iframe address remains known. */
  goBack(): void {
    if (this.disposed || this.mode === 'switching') return
    if (this.mode === 'chrome') this.presentation.chromeCommand?.('back')
    else this.load(this.navigation.back())
  }
  /** Move through application-known history while the iframe address remains known. */
  goForward(): void {
    if (this.disposed || this.mode === 'switching') return
    if (this.mode === 'chrome') this.presentation.chromeCommand?.('forward')
    else this.load(this.navigation.forward())
  }
  /** Reload the last application-known address. */
  reload(): void {
    if (this.disposed || this.mode === 'switching') return
    if (this.mode === 'chrome') this.presentation.chromeCommand?.('reload')
    else this.load(this.navigation.reload())
  }

  /** @returns after the presentation has been removed; repeated calls join disposal. */
  dispose(): Promise<void> {
    if (this.disposal !== undefined) return this.disposal
    this.disposed = true
    this.presentation.dispose()
    this.disposal = Promise.resolve()
    return this.disposal
  }

  private setSandbox(enabled: boolean): void {
    if (this.disposed || enabled === this.sandboxed) return
    this.sandboxed = enabled
    if (this.store.getSnapshot().target === undefined) {
      this.store.set({ ...this.store.getSnapshot(), sandboxEnabled: enabled })
      return
    }
    this.load(this.navigation.reload())
  }

  private load(request: ReturnType<BrowserNavigation['navigate']> | undefined): void {
    if (request === undefined) return
    this.error = undefined
    this.publish()
    this.presentation.show({ target: request.target, revision: request.revision, sandboxed: this.sandboxed })
  }

  private snapshot(): BrowserFrameState {
    const state = this.navigation.snapshot
    const target = BrowserNavigation.current(state)
    if (this.chrome !== undefined && this.mode !== undefined) {
      return { ...this.chrome, address: this.chrome.target === undefined ? 'empty' : 'observed',
        mode: this.mode, loading: this.chromeLoading, error: this.error, sandboxEnabled: undefined }
    }
    return { target, address: target === undefined ? 'empty' : state.navigation.status === 'unknown' ? 'unknown' : 'requested',
      loading: state.navigation.status === 'loading' && this.error === undefined,
      canGoBack: this.navigation.canGoBack, canGoForward: this.navigation.canGoForward,
      error: this.error, sandboxEnabled: this.sandbox === undefined ? undefined : this.sandboxed,
      ...(this.mode === undefined ? {} : { mode: this.mode }) }
  }

  private publish(): void {
    this.store.set(this.snapshot())
    this.options.persist(this.navigation.snapshot)
  }
}
