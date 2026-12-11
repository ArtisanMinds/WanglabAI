/** One Sidebar view's Session reference, retained bodies and committed mount lifetime. */
import type { ISessions, SessionReference } from '@deepseek-ai/dsh-api-session-controller/client'
import type { SessionId } from '@deepseek-ai/dsh-session/types'
import type { TabId } from '@deepseek-ai/dsh-client-ui-dockkit/client'

declare module '@deepseek-ai/dsh-api-session-controller/client' {
  interface SessionReferenceSourceMap {
    sidebarView: unknown
  }
}

/** Owns its reference until retirement finishes or the Sidebar plugin shuts down. */
export class SidebarSessionView {
  /** Session reference released exclusively by this View. */
  readonly reference: SessionReference
  private readonly tabs = new Map<TabId, number>()
  private mounts = 0
  private retired = false
  private disposed = false
  private opened = false
  private prepared = false
  private frame: number | undefined
  private stopOpening: (() => void) | undefined

  /**
   * @param sessionId - Session displayed by this view.
   * @param sessions - allocator for this view's independent reference.
   * @param onDispose - removes this view from the collection's index before reference release.
   * @param onTabRelease - reconsiders retention after a body releases its hold.
   * @param onContentReady - publishes when the committed view may prepare tab content.
   */
  constructor(
    readonly sessionId: SessionId,
    sessions: ISessions,
    private readonly onDispose: (view: SidebarSessionView) => void,
    private readonly onTabRelease: (view: SidebarSessionView) => void,
    private readonly onContentReady?: (view: SidebarSessionView) => void,
  ) {
    this.reference = sessions.retain(sessionId, { source: 'sidebarView', facets: { conversation: true } })
    void this.reference.ready.then((binding) => {
      if (this.retired) return
      const inspect = (): void => {
        this.opened = binding.session.getSnapshot().openState === 'open'
        if (this.opened) this.prepareContent()
        else this.cancelFrame()
      }
      this.stopOpening = binding.session.subscribe(inspect)
      inspect()
    }).catch((error: unknown) => {
      if (!this.disposed && !this.retired) console.error('Sidebar Session opening failed:', error)
    })
  }

  /** Whether the open Session and committed root have allowed a conversation paint before tab preparation. */
  get contentReady(): boolean {
    return this.prepared
  }

  /** Whether an initialized retained body still needs this view. */
  get hasRetainedTabs(): boolean {
    return this.tabs.size > 0
  }

  /**
   * Keep a retired View's reference until its committed roots finish unmounting.
   * @returns cleanup to call once for this root; the final cleanup releases a retired View.
   */
  mount(): () => void {
    this.mounts += 1
    this.prepareContent()
    return () => {
      this.mounts -= 1
      if (this.mounts === 0) this.cancelFrame()
      if (this.retired && this.mounts === 0) this.dispose()
    }
  }

  /**
   * Hold an initialized body until unmount or occurrence cancellation.
   * @param tabId - initialized body identity.
   * @param signal - occurrence lifetime; closing and undoing a tab creates a new lifetime.
   * @returns idempotent release of this body's hold.
   */
  readonly retainTab = (tabId: TabId, signal: AbortSignal): (() => void) => {
    if (signal.aborted || this.disposed) return () => {}
    this.tabs.set(tabId, (this.tabs.get(tabId) ?? 0) + 1)
    let held = true
    const release = (): void => {
      if (!held) return
      held = false
      signal.removeEventListener('abort', release)
      const count = this.tabs.get(tabId) as number
      if (count === 1) this.tabs.delete(tabId)
      else this.tabs.set(tabId, count - 1)
      this.onTabRelease(this)
    }
    signal.addEventListener('abort', release, { once: true })
    return release
  }

  /** End a withdrawn view after its existing committed mounts finish. */
  retire(): void {
    this.retired = true
    this.cancelFrame()
    this.stopOpening?.()
    this.stopOpening = undefined
    if (this.mounts === 0) this.dispose()
  }

  /** Release once; plugin shutdown does not wait for remaining React mounts. */
  dispose(): void {
    if (this.disposed) return
    this.disposed = true
    this.retired = true
    this.cancelFrame()
    this.stopOpening?.()
    this.stopOpening = undefined
    this.onDispose(this)
    this.reference.release()
  }

  private prepareContent(): void {
    if (this.retired || this.prepared || !this.opened || this.mounts === 0 || this.frame !== undefined) return
    const publish = (): void => {
      this.frame = undefined
      if (this.retired || this.prepared || this.mounts === 0
        || this.reference.binding.session.getSnapshot().openState !== 'open') return
      this.prepared = true
      this.stopOpening?.()
      this.stopOpening = undefined
      this.onContentReady?.(this)
    }
    if (typeof requestAnimationFrame !== 'function') {
      queueMicrotask(publish)
      return
    }
    // A second frame leaves one paint for the conversation before content work starts.
    this.frame = requestAnimationFrame(() => {
      this.frame = requestAnimationFrame(publish)
    })
  }

  private cancelFrame(): void {
    if (this.frame === undefined) return
    cancelAnimationFrame(this.frame)
    this.frame = undefined
  }
}
