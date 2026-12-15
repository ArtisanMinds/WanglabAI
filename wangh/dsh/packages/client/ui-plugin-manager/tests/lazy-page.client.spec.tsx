// @vitest-environment jsdom
/** Built entry and real module-loader retry preserve the management registrations. */
import { existsSync, readFileSync } from 'node:fs'
import { join, resolve } from 'node:path'
import { Context, Service } from '@deepseek-ai/cordis'
import { createSnapshotStore } from '@deepseek-ai/dsh-client-store'
import { LocaleRuntime } from '@deepseek-ai/dsh-client-locale/client'
import { SlotRegistry } from '@deepseek-ai/dsh-client-ui-renderer/client'
import { allowAllAccess, allowAllAccessPlugin, bindSnapshotSelector, contextMenuHook, responsiveHooks, TestRemote, themeHooks } from '@deepseek-ai/dsh-client-test-runtime'
import * as settings from '@deepseek-ai/dsh-client-ui-settings/client'
import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, describe, expect, it, onTestFinished, vi } from 'vitest'
import type { ComponentType } from 'react'
import type { PanelInfo } from '@deepseek-ai/dsh-client-ui-layout/client'
import { createClientModuleSystem, type ClientModuleLoaderTarget, type DshWindow } from '../../modules/src/client/index.ts'
import type { ClientSyncFace, PluginManagerPageProps } from '../src/client/PluginManagerPage.tsx'
import type { PluginManagerFace } from '../src/client/manager-store.ts'
import type { createNavigationStore } from '../src/client/navigation-store.ts'
import type { PluginHeaderLayoutFace } from '../src/client/header-scroll.ts'

const ID = '@deepseek-ai/dsh-client-ui-plugin-manager'
const CHUNK = 'client.PluginManagerPage.js'
const artifactDir = process.env.DSH_PLUGIN_MANAGER_BUNDLE_DIR ?? resolve('packages/client/ui-plugin-manager/lib')
const splitBuilt = existsSync(join(artifactDir, 'client.js')) && existsSync(join(artifactDir, CHUNK))
const contexts: Context[] = []
const win = window as DshWindow
const ignoreChunkError = (event: ErrorEvent): void => {
  if (event.error instanceof Error && event.error.message === 'page transport failed') event.preventDefault()
}

afterEach(async () => {
  cleanup()
  vi.restoreAllMocks()
  window.removeEventListener('error', ignoreChunkError)
  for (const ctx of contexts.splice(0)) await ctx.fiber.dispose()
  delete win.__ModuleLoader__
  for (const style of document.querySelectorAll('style')) style.remove()
})

async function bench(language: 'en' | 'zh' = 'en', realPage = false) {
  if (realPage) {
    const fontsDescriptor = Object.getOwnPropertyDescriptor(document, 'fonts')
    Object.defineProperty(document, 'fonts', { configurable: true, value: new EventTarget() })
    onTestFinished(() => {
      if (fontsDescriptor === undefined) Reflect.deleteProperty(document, 'fonts')
      else Object.defineProperty(document, 'fonts', fontsDescriptor)
    })
  }
  const ctx = new Context()
  contexts.push(ctx)
  await ctx.plugin(SlotRegistry).await()
  await ctx.plugin(allowAllAccessPlugin).await()
  const slots = ctx.get('slots') as SlotRegistry
  const locale = new LocaleRuntime(ctx)
  locale.setLocale(language)
  ctx.provide('locale', locale)
  class LocaleHolder extends Service {
    constructor(serviceCtx: Context) { super(serviceCtx, 'localeHolder') }
  }
  new LocaleHolder(ctx)
  const list = vi.fn(async () => ({ ok: true as const, value: { entries: [], managementAvailable: true } }))
  const listBundles = vi.fn(async () => ({ ok: true as const, value: [] }))
  new TestRemote(ctx, {
    settings: { describe: vi.fn(async () => ({ ok: true as const, value: { writable: true, hasDocument: true, namespaces: [] } })) },
    pluginInventory: { list },
    pluginRegistryProbe: { fastest: vi.fn(async () => ({ ok: true as const, value: null })) },
    pluginManager: {
      listBundles,
      listPlugins: vi.fn(async () => ({ ok: true as const, value: [] })),
      registries: vi.fn(async () => ({ ok: true as const, value: { registry: null, fallbackRegistries: [], resolved: null } })),
    },
  })
  const panelInfo = createSnapshotStore<PanelInfo>({ activePanelId: null })
  ctx.provide('layout', { panelInfo, selectPanel: (activePanelId: PanelInfo['activePanelId']) => { panelInfo.set({ activePanelId }) },
    beginNavigation: () => new AbortController().signal, toggleSidebar: vi.fn(), openRightbar: vi.fn(), closeRightbar: vi.fn() })
  await ctx.plugin(settings).await()
  slots.register({ name: 'root', children: {
    main: { kind: 'keyed', scope: 'root' }, 'shell.overlay': { kind: 'list', scope: 'root' },
    'sidebar.panellist': { kind: 'list', scope: 'root' },
  } } as never, () => null)
  const url = `plugins/??${ID}/client.js&rev=test`
  const chunkUrl = `plugins/${ID}/${CHUNK}?rev=test`
  const gates: Array<{ succeed(): void; fail(): void }> = []
  const received = vi.fn<(props: PluginManagerPageProps) => void>()
  const loadBundle = vi.fn(async (requested: string) => {
    if (requested === url) {
      // Execute the published registration through the same window loader target.
      // oxlint-disable-next-line typescript/no-implied-eval, typescript/no-unsafe-call
      new Function(readFileSync(join(artifactDir, 'client.js'), 'utf8'))()
      return
    }
    if (requested !== chunkUrl) throw new Error(`unexpected bundle ${requested}`)
    if (realPage) {
      // oxlint-disable-next-line typescript/no-implied-eval, typescript/no-unsafe-call
      new Function(readFileSync(join(artifactDir, CHUNK), 'utf8'))()
      return
    }
    await new Promise<void>((resolveLoad, rejectLoad) => {
      gates.push({ fail: () => { rejectLoad(new Error('page transport failed')) }, succeed: () => {
        win.__ModuleLoader__!.load({ id: ID, chunk: CHUNK, factory: () => ({
          createPluginManagerPage: () => (props: PluginManagerPageProps) => {
            received(props)
            return <div data-testid="loaded-page" />
          },
        }) })
        resolveLoad()
      } })
    })
  })
  const target: ClientModuleLoaderTarget = { mode: 'queue', pendingQueue: [], load: () => {},
    create: () => { throw new Error('fixture owns the module system') } }
  win.__ModuleLoader__ = target
  const loader = createClientModuleSystem(target, { id: 'fixture/bootstrap', exports: {} }, {
    boot: { rev: 'test', entries: [{ id: ID, url, rev: 'test' }], batches: [{ phase: 'application', url, rev: 'test', entries: [ID] }] },
    staticModules: Object.entries({
      react: await import('react'), 'react/jsx-runtime': await import('react/jsx-runtime'),
      'react-dom': await import('react-dom'),
      '@deepseek-ai/cordis': await import('@deepseek-ai/cordis'),
      '@deepseek-ai/dsh-client-store': await import('@deepseek-ai/dsh-client-store'),
      '@deepseek-ai/dsh-client-ui-slots/client': await import('@deepseek-ai/dsh-client-ui-slots/client'),
      '@deepseek-ai/dsh-client-ui-primitives/client': await import('@deepseek-ai/dsh-client-ui-primitives/client'),
    }).map(([id, exports]) => ({ id, factory: () => exports })), loadBundle,
  })
  ctx.provide('modules', loader)
  const plugin = await loader.import(ID) as { apply(ctx: Context): void; inject: string[] }
  const fiber = ctx.plugin(plugin)
  await fiber.await()
  const entry = slots.entries('main')[0]!
  const Page = entry.component as ComponentType<PluginManagerPageProps>
  const face = entry.inject!() as PluginManagerFace & PluginHeaderLayoutFace & ClientSyncFace & Record<string, unknown>
  const navigation = (entry.store as ReturnType<typeof createNavigationStore>).create()
  const unusedHook = (): never => { throw new Error('page does not consume conversation state') }
  const props: PluginManagerPageProps = {
    ...face, ...allowAllAccess, useContextMenu: contextMenuHook(), t: locale.bind('pluginManager'), renderSlot: () => null,
    ...responsiveHooks(), ...themeHooks(),
    renderFactorySlot: () => null,
    useStore: bindSnapshotSelector(navigation), actions: navigation.actions,
    useClientSync: bindSnapshotSelector(face.hooks.clientSync),
    usePluginManager: bindSnapshotSelector(face.hooks.pluginManager),
    useConfigLedger: bindSnapshotSelector(face.hooks.configLedger),
    useConfigurations: bindSnapshotSelector(face.hooks.configurations),
    usePluginTabs: bindSnapshotSelector(face.hooks.pluginTabs),
    useBundleDetails: bindSnapshotSelector(face.hooks.bundleDetails),
    useLocale: bindSnapshotSelector(face.hooks.locale),
    usePanelInfo: unusedHook, useWorkspaces: unusedHook, useSessions: unusedHook,
    useSessionStatus: unusedHook, useSessionRetainInfo: unusedHook, useResource: unusedHook,
  }
  return { ctx, slots, list, listBundles, Page, props, gates, loadBundle, received, url, chunkUrl, fiber }
}

describe('deferred Plugins page', () => {
  it.skipIf(!splitBuilt)('registers navigation and services without requesting or reading the page until rendered', async () => {
    const b = await bench()
    expect(b.loadBundle.mock.calls.map(([url]) => url)).toEqual([b.url])
    expect(b.list).not.toHaveBeenCalled()
    b.ctx.pluginNavigation.openBundle('test-package')
    expect(b.slots.entries('main')).toHaveLength(1)
    expect(b.slots.entries('sidebar.panellist')).toHaveLength(1)
    expect(b.gates).toHaveLength(0)
    render(<b.Page {...b.props} />)
    expect(await screen.findByRole('status', { name: 'Reading plugins…' })).toBeDefined()
    expect(b.gates).toHaveLength(1)
    await act(async () => { b.gates[0]!.succeed() })
    expect(await screen.findByTestId('loaded-page')).toBeDefined()
    expect(b.received.mock.lastCall?.[0].t('retry')).toBe('Retry')
    await b.fiber.dispose()
    expect(b.slots.entries('main')).toHaveLength(0)
    expect(b.ctx.get('pluginNavigation')).toBeUndefined()
  })

  it.skipIf(!splitBuilt)('contains transport failure, preserves the panel, and retries a new request', async () => {
    vi.spyOn(console, 'error').mockImplementation(() => {})
    window.addEventListener('error', ignoreChunkError)
    const b = await bench('zh')
    const view = render(<b.Page {...b.props} />)
    await waitFor(() => { expect(b.gates).toHaveLength(1) })
    await act(async () => { b.gates[0]!.fail() })
    expect((await screen.findByRole('alert')).textContent).toContain('无法加载插件页面')
    expect(view.container.querySelector('[data-slot-error]')).toBeNull()
    expect(b.slots.entries('main')).toHaveLength(1)
    fireEvent.click(screen.getByRole('button', { name: '重试' }))
    await waitFor(() => { expect(b.gates).toHaveLength(2) })
    await act(async () => { b.gates[1]!.succeed() })
    expect(await screen.findByTestId('loaded-page')).toBeDefined()
    expect(screen.queryByRole('alert')).toBeNull()
    expect(b.loadBundle.mock.calls.filter(([url]) => url === b.chunkUrl)).toHaveLength(2)
  })

  it.skipIf(!splitBuilt)('executes the published page factory with the live controller and navigation props', async () => {
    const b = await bench('en', true)
    expect(b.listBundles).not.toHaveBeenCalled()
    render(<b.Page {...b.props} />)
    expect(await screen.findByRole('button', { name: 'Add plugin' })).toBeDefined()
    await waitFor(() => { expect(b.listBundles).toHaveBeenCalledTimes(1) })
    expect(b.list).not.toHaveBeenCalled()
    expect(await screen.findByText('No plugins are installed yet.')).toBeDefined()
    expect(b.loadBundle.mock.calls.map(([url]) => url)).toEqual([b.url, b.chunkUrl])
  })

  it.skipIf(!splitBuilt)('publishes the renderer as a separate asynchronous chunk', () => {
    const entry = readFileSync(join(artifactDir, 'client.js'), 'utf8')
    const pkg = JSON.parse(readFileSync(resolve('packages/client/ui-plugin-manager/package.json'), 'utf8')) as { files: string[] }
    expect(pkg.files).toContain('lib/client.*.js')
    expect(entry).toMatch(/require\.async\(["'`]\.\/client\.PluginManagerPage\.js["'`]\)/u)
    expect(entry).not.toContain('function PluginManagerPage(')
    expect(entry).not.toMatch(/\brequire\(["'`]\.\/client\.PluginManagerPage\.js["'`]\)/u)
    expect(readFileSync(join(artifactDir, CHUNK), 'utf8')).toContain('function PluginManagerPage(')
  })
})
