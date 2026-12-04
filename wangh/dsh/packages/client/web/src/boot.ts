/**
 * Web boot kernel. It owns only the module system, Cordis loader, and a
 * framework-free boot page; plugin composition and the renderer handoff are
 * `bootClient` and `mountClient`. The dynamic UI renderer receives the mount
 * point after the activation audit accepts the client tree.
 * @module @deepseek-ai/dsh-client-web/src/boot
 */
import { Context } from '@deepseek-ai/cordis'
import type {
  BootManifest, ClientModuleCreateOptions, ClientModuleSystem, DshWindow,
} from '@deepseek-ai/dsh-client-modules/client'
import { assertEntriesActive, bootClient } from './boot-client.ts'
import { BootPage } from './boot-page.ts'
import { mountClient } from './mount.ts'
import { getStaticModules } from './seed.ts'
import { installWindowDragRecall } from './window-drag/recall.ts'
import './base.css'

/** Module transport hook replaced by jsdom tests. */
export type BootSeams = Pick<ClientModuleCreateOptions, 'loadBundle' | 'resolveAsset'>

/** Browser boot entry consumed by `apps/web`. */
export class AppWebEntry {
  private readonly container: HTMLElement
  private readonly seams: BootSeams | undefined
  private readonly page: BootPage
  private ctx: Context | undefined
  private stopDragRecall: (() => void) | undefined
  private modules: ClientModuleSystem | undefined
  private manifest!: BootManifest
  private readonly bootSettled = Promise.withResolvers<void>()
  private readonly window: Window | null
  private onFailure: ((reason: unknown) => void) | undefined
  private mounted = false
  private failed = false
  private disposed = false
  private replayingRebind = false
  private pendingRebind: MessageEvent | undefined
  private recovery: Promise<void> | undefined

  /**
   * Draw the boot page; {@link run} starts the loader.
   * @param container - Application mount point.
   * @param seams - Optional module transport replacement.
   */
  constructor(container: HTMLElement, seams?: BootSeams) {
    this.container = container
    this.seams = seams
    this.page = new BootPage(container)
    this.window = container.ownerDocument.defaultView
    this.window?.addEventListener('message', this.receiveRebind, true)
  }

  /**
   * Load and activate every client entry, audit activation, then hand the
   * mount point to the UI renderer. A required-entry failure remains visible
   * on the boot page; optional-entry failures are reported to the console and
   * the application mounts without them.
   * @param onFailure - Optional carrier-owned fatal presentation; keeps the boot page visible.
   * @returns Resolves after application mount or failure reporting.
   */
  async run(onFailure?: (reason: unknown) => void): Promise<void> {
    this.onFailure = onFailure
    try {
      // Boot-readiness gate: whichever bootstrap applies the injection table
      // settles this deferred once every row has taken effect — the served
      // index resolves it in the rendered tail, so the await returns on the
      // next microtask; an asynchronous bootstrap resolves it after its last
      // row, or rejects it into the failure rendering below. An absent global
      // means no bootstrap owns the document and there is nothing to wait for.
      await (globalThis as { __DSH_BOOT_READY__?: { promise: Promise<void> } }).__DSH_BOOT_READY__?.promise
      const win = globalThis as DshWindow
      const moduleLoader = win.__ModuleLoader__
      if (moduleLoader === undefined) {
        throw new Error('web boot: window.__ModuleLoader__ bootstrap facade is missing')
      }
      // A pre-injected transport (the worker preview page) owns bundle and asset
      // bytes; its loadBundle and resolveAsset are the defaults and explicit seams still win. The global
      // is `ClientTransportHooks`, owned by @deepseek-ai/dsh-client-connection;
      // this structural slice reads two optional members without adding a
      // package edge.
      const transport = (globalThis as {
        __DSH_TRANSPORT__?: Pick<ClientModuleCreateOptions, 'loadBundle' | 'resolveAsset'>
      }).__DSH_TRANSPORT__
      const modules = moduleLoader.create({
        boot: win.__DSH_BOOT__,
        staticModules: getStaticModules(),
        ...transport?.loadBundle === undefined ? {} : { loadBundle: transport.loadBundle },
        ...transport?.resolveAsset === undefined ? {} : { resolveAsset: transport.resolveAsset },
        ...this.seams,
      })
      this.modules = modules
      this.manifest = modules.manifest

      const prefetching = this.prefetchImmediateTier(modules)
      const ctx = new Context()
      this.ctx = ctx
      this.page.setTotal(this.manifest.plugins.length)
      await prefetching
      await bootClient({
        ctx,
        modules,
        manifest: this.manifest,
        // A failed entry may be optional; only the audit decides whether the boot page reports a failure.
        onEntryState: (name, state) => {
          if (state !== 'failed') this.page.setState(name, state)
        },
      })
      this.replayPendingRebind()
      await this.mount(ctx)
    } catch (reason) {
      this.reportFailure(reason)
    } finally {
      this.bootSettled.resolve()
    }
  }

  /** Dispose the client plugin tree and whichever page owns the mount point. */
  async dispose(): Promise<void> {
    this.disposed = true
    this.pendingRebind = undefined
    this.window?.removeEventListener('message', this.receiveRebind, true)
    this.stopDragRecall?.()
    this.stopDragRecall = undefined
    const ctx = this.ctx
    this.ctx = undefined
    try {
      if (ctx !== undefined) await ctx.fiber.dispose()
    } finally {
      try {
        await this.modules?.dispose()
      } finally {
        this.page.dispose()
      }
    }
  }

  /** Keep an early host retry until its Loader and navigation listener exist. */
  private readonly receiveRebind = (event: MessageEvent): void => {
    const win = this.window
    if (win === null || win.parent === win || this.mounted || this.disposed || this.replayingRebind
      || event.source !== win.parent || event.origin !== win.location.origin
      || typeof event.data !== 'object' || event.data === null
      || event.data.type !== 'wangh:dsh:chat-rebind'
      || typeof event.data.requestId !== 'string' || !/^[A-Za-z0-9-]{1,128}$/.test(event.data.requestId)) return
    // A failed graph can still have a live navigation service. It must not
    // acknowledge another failed activation before the graph has been repaired.
    if (this.failed) event.stopImmediatePropagation()
    this.pendingRebind = event
    if (this.recovery !== undefined) return
    this.recovery = this.recoverBoot().finally(() => { this.recovery = undefined })
  }

  /** Retry only failed entries; healthy services retain drafts and attachment ownership. */
  private async recoverBoot(): Promise<void> {
    await this.bootSettled.promise
    if (this.disposed) return
    let replayed: MessageEvent | undefined
    try {
      const ctx = this.ctx
      const modules = this.modules
      if (!this.mounted) {
        if (ctx === undefined || modules === undefined || ctx.get('loader') === undefined) {
          throw new Error('web boot: no resident Loader is available for recovery')
        }
        await modules.entries.retry()
        if (this.disposed) return
        await assertEntriesActive(ctx, modules)
      }
      // The recovered navigation service must accept the original request id
      // before rendering can acknowledge it. Its existing parser owns validation.
      replayed = this.replayPendingRebind()
      if (!this.mounted && ctx !== undefined) await this.mount(ctx)
      this.replayPendingRebind()
    } catch (reason) {
      if (this.disposed) return
      const request = this.pendingRebind ?? replayed
      this.pendingRebind = undefined
      this.reportFailure(reason)
      if (request !== undefined) this.window?.parent.postMessage({
        type: 'wangh:dsh:chat-rebound',
        requestId: request.data.requestId,
        sessionId: request.data.sessionId,
        workspaceRoot: request.data.workspaceRoot,
        error: reason instanceof Error ? reason.message : String(reason),
      }, this.window.location.origin)
    }
  }

  /** Deliver a retained host request through the ordinary validated navigation bridge. */
  private replayPendingRebind(): MessageEvent | undefined {
    const event = this.pendingRebind
    this.pendingRebind = undefined
    if (event === undefined || this.disposed) return event
    this.replayingRebind = true
    try {
      this.window?.dispatchEvent(new MessageEvent('message', {
        data: event.data, origin: event.origin, source: event.source,
      }))
    } finally {
      this.replayingRebind = false
    }
    return event
  }

  /** Complete the renderer handoff without replacing the root Context. */
  private async mount(ctx: Context): Promise<void> {
    // Install before the first mount so Electron measures the rendered surface.
    this.stopDragRecall ??= installWindowDragRecall({ document: this.container.ownerDocument })
    await new Promise<void>((resolve, reject) => {
      void mountClient(ctx, this.container, resolve).catch(reject)
    })
    this.mounted = true
    this.failed = false
  }

  /** Report startup failure to the carrier as well as the framework-free boot page. */
  private reportFailure(reason: unknown): void {
    this.failed = true
    console.error(reason)
    if (this.onFailure !== undefined) this.onFailure(reason)
    else this.page.fail(reason instanceof Error ? reason.message : String(reason))
    const host = globalThis as { __DSH_SESSION_ID__?: unknown; __DSH_EMBEDDED__?: unknown }
    const win = this.window
    if (win !== null && win.parent !== win && host.__DSH_EMBEDDED__ === true
      && typeof host.__DSH_SESSION_ID__ === 'string') {
      win.parent.postMessage({
        type: 'wangh:dsh:runtime-state', sessionId: host.__DSH_SESSION_ID__, ready: false,
        error: reason instanceof Error ? reason.message : String(reason),
      }, win.location.origin)
    }
  }

  /** Prefetch stage-one bundles and their dynamic requests before concurrent plugin imports. */
  private async prefetchImmediateTier(modules: ClientModuleSystem): Promise<void> {
    await Promise.all(this.manifest.plugins
      .filter(row => row.immediately)
      .map(row => modules.prefetch(row.id).catch((_prefetchError: unknown) => {
        // Prefetch only starts transport early; the Loader import retries and reports this bundle failure.
      })))
  }
}
