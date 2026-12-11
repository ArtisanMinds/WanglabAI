// @vitest-environment jsdom
/** Built entry, real module-loader retry, and slot survival during deferred rendering. */
import { existsSync, readFileSync, readdirSync } from 'node:fs'
import { join, resolve } from 'node:path'
import { useState, type ComponentProps } from 'react'
import { act, cleanup, fireEvent, screen, waitFor } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { LocaleRuntime } from '@deepseek-ai/dsh-client-locale/client'
import { SlotTestRuntime } from '@deepseek-ai/dsh-client-test-runtime'
import { UiConversation } from '@deepseek-ai/dsh-client-ui-conversation/client'
import { SessionId } from '@deepseek-ai/dsh-session/types'
import {
  createClientModuleSystem, type ClientModuleLoaderTarget, type DshWindow,
} from '../../modules/src/client/index.ts'
import type { TrajectoryView } from '../src/client/TrajectoryView.tsx'
import { en, zh } from '../src/client/locales.ts'

const ID = '@deepseek-ai/dsh-client-ui-trajectory'
const CHUNK = 'client.TrajectoryView.js'
// Acceptance builds may live outside lib; ordinary package builds use the same checks.
const artifactDir = process.env.DSH_TRAJECTORY_BUNDLE_DIR ?? resolve('packages/client/ui-trajectory/lib')
const entryPath = join(artifactDir, 'client.js')
const splitBuilt = existsSync(entryPath) && existsSync(join(artifactDir, CHUNK))
const runtimes: SlotTestRuntime[] = []
const win = window as DshWindow
const ignoreExpectedChunkError = (event: ErrorEvent) => {
  if (event.error instanceof Error && event.error.message === 'chunk transport failed') event.preventDefault()
}

afterEach(async () => {
  cleanup()
  vi.restoreAllMocks()
  window.removeEventListener('error', ignoreExpectedChunkError)
  for (const runtime of runtimes.splice(0)) await runtime.dispose()
  delete win.__ModuleLoader__
  for (const style of document.querySelectorAll('style')) style.remove()
})

async function bench(language: 'en' | 'zh' = 'en') {
  const runtime = await SlotTestRuntime.create()
  runtimes.push(runtime)
  runtime.remote.provideNamespaces({ toolResults: {
    watch: () => { throw new Error('This renderer fixture does not open live tool results') },
  } })
  const locale = new LocaleRuntime(runtime.ctx)
  runtime.ctx.provide('locale', locale)
  runtime.slots.installLocale(locale)
  locale.setLocale(language)
  new UiConversation(runtime.ctx, runtime.sessions)
  const sessionId = SessionId('lazy-trajectory')
  await runtime.sessions.add({ id: sessionId, session: { loadOlder: () => Promise.resolve() } })
  const reference = runtime.sessions.retainFor(runtime.ctx, sessionId)
  await reference.ready
  const received = vi.fn<(props: ComponentProps<typeof TrajectoryView>) => void>()
  const openView = vi.fn()
  await runtime.root.declare({ 'conversation.view': { kind: 'list', scope: 'session' } },
    ({ renderSlot, SessionProvider }) => {
      const [view, setView] = useState('chat')
      return <SessionProvider session={reference}>
        <button onClick={() => { setView('chat') }}>Chat</button>
        <button onClick={() => { setView('trajectory') }}>Trajectory</button>
        {view === 'chat' ? <div data-testid="chat-body" /> : renderSlot('conversation.view', {
          inspectCall: undefined, inspectRequest: undefined, viewRequest: null, openView, completeViewRequest: () => {},
        }, { only: 'trajectory' })}
      </SessionProvider>
    })
  const url = `plugins/??${ID}/client.js&rev=test`
  const chunkUrl = `plugins/${ID}/${CHUNK}?rev=test`
  const gates: Array<{ succeed(): void; fail(): void }> = []
  const loadBundle = vi.fn(async (requested: string) => {
    if (requested === url) {
      // Deliberately execute the built browser registration in its window scope.
      // oxlint-disable-next-line typescript/no-implied-eval, typescript/no-unsafe-call
      new Function(readFileSync(entryPath, 'utf8'))()
      return
    }
    if (requested !== chunkUrl) throw new Error(`unexpected bundle ${requested}`)
    await new Promise<void>((resolveLoad, rejectLoad) => {
      gates.push({
        fail: () => { rejectLoad(new Error('chunk transport failed')) },
        succeed: () => {
          // The real loader governs arrival/cache; a small renderer isolates the entry boundary.
          win.__ModuleLoader__!.load({ id: ID, chunk: CHUNK, factory: () => ({
            TrajectoryView: (props: ComponentProps<typeof TrajectoryView>) => {
              received(props)
              return <div data-testid="loaded-trajectory" />
            },
          }) })
          resolveLoad()
        },
      })
    })
  })
  const target: ClientModuleLoaderTarget = {
    mode: 'queue', pendingQueue: [], load: () => {},
    create: () => { throw new Error('the fixture creates its module system directly') },
  }
  win.__ModuleLoader__ = target
  const loader = createClientModuleSystem(target, { id: 'fixture/bootstrap', exports: {} }, {
    boot: { rev: 'test', entries: [{ id: ID, url, rev: 'test' }], batches: [
      { phase: 'application', url, rev: 'test', entries: [ID] },
    ] },
    staticModules: Object.entries({
      react: await import('react'),
      'react/jsx-runtime': await import('react/jsx-runtime'),
      '@deepseek-ai/dsh-client-store': await import('@deepseek-ai/dsh-client-store'),
      '@deepseek-ai/dsh-client-ui-primitives/client': await import('@deepseek-ai/dsh-client-ui-primitives/client'),
    }).map(([id, exports]) => ({ id, factory: () => exports })),
    loadBundle,
  })
  const plugin = await loader.import(ID) as Parameters<SlotTestRuntime['mount']>[0]
  await runtime.mount(plugin)
  return { runtime, locale, sessionId, openView, received, gates, loadBundle, url, chunkUrl }
}

describe('deferred trajectory entry', () => {
  it('owns its loading, failure, and retry copy in both standalone dictionaries', () => {
    for (const dictionary of [zh, en]) {
      for (const key of ['history.loadingTrajectory', 'view.loadFailed', 'details.retry'] as const) {
        expect(dictionary[key]).toBeTruthy()
        expect(dictionary[key]).not.toBe(key)
      }
    }
  })

  it.skipIf(!splitBuilt)('does not request the renderer until selected and keeps Chat available while loading', async () => {
    const b = await bench()
    expect(b.loadBundle.mock.calls.map(([url]) => url)).toEqual([b.url])
    b.runtime.renderRoot()
    expect(screen.getByTestId('chat-body')).toBeDefined()
    expect(b.gates).toHaveLength(0)
    fireEvent.click(screen.getByRole('button', { name: 'Trajectory' }))
    expect(await screen.findByRole('status', { name: 'Loading trajectory…' })).toBeDefined()
    expect(b.gates).toHaveLength(1)
    fireEvent.click(screen.getByRole('button', { name: 'Chat' }))
    expect(screen.getByTestId('chat-body')).toBeDefined()
    fireEvent.click(screen.getByRole('button', { name: 'Trajectory' }))
    expect(b.gates).toHaveLength(1)
    await act(async () => { b.gates[0]!.succeed() })
    expect(await screen.findByTestId('loaded-trajectory')).toBeDefined()
    expect(b.received.mock.lastCall?.[0]).toMatchObject({ sessionId: b.sessionId, openView: b.openView })
    expect(b.received.mock.lastCall?.[0].t('details.retry')).toBe('Retry')
  })

  it.skipIf(!splitBuilt)('contains rejection without retiring the slot and retries a fresh chunk request', async () => {
    vi.spyOn(console, 'error').mockImplementation(() => {})
    window.addEventListener('error', ignoreExpectedChunkError)
    const b = await bench('zh')
    const view = b.runtime.renderRoot()
    fireEvent.click(screen.getByRole('button', { name: 'Trajectory' }))
    expect(await screen.findByRole('status', { name: '正在加载轨迹…' })).toBeDefined()
    await act(async () => { b.gates[0]!.fail() })
    expect((await screen.findByRole('alert')).textContent).toContain('无法加载轨迹')
    expect(view.container.querySelector('[data-slot-error]')).toBeNull()
    expect(b.runtime.slots.entries('conversation.view').map(entry => entry.options.id)).toEqual(['trajectory'])
    fireEvent.click(screen.getByRole('button', { name: 'Chat' }))
    expect(screen.getByTestId('chat-body')).toBeDefined()
    fireEvent.click(screen.getByRole('button', { name: 'Trajectory' }))
    expect(await screen.findByRole('button', { name: '重试' })).toBeDefined()
    fireEvent.click(screen.getByRole('button', { name: '重试' }))
    await waitFor(() => { expect(b.gates).toHaveLength(2) })
    expect(screen.getByRole('status', { name: '正在加载轨迹…' })).toBeDefined()
    await act(async () => { b.gates[1]!.succeed() })
    expect(await screen.findByTestId('loaded-trajectory')).toBeDefined()
    expect(screen.queryByRole('alert')).toBeNull()
    expect(b.loadBundle.mock.calls.filter(([url]) => url === b.chunkUrl)).toHaveLength(2)
    expect(b.runtime.slots.entries('conversation.view')).toHaveLength(1)
  })

  it.skipIf(!splitBuilt)('publishes the lazy chunk and keeps every built chunk self-contained', () => {
    const entry = readFileSync(entryPath, 'utf8')
    const pkg = JSON.parse(readFileSync(resolve('packages/client/ui-trajectory/package.json'), 'utf8')) as { files: string[] }
    expect(pkg.files).toContain('lib/client.*.js')
    expect(['"', "'", '`'].some(quote => entry.includes(`require.async(${quote}./${CHUNK}${quote})`))).toBe(true)
    expect(entry).not.toContain('function TrajectoryView(')
    for (const file of readdirSync(artifactDir).filter(file => file.endsWith('.js'))) {
      expect(readFileSync(join(artifactDir, file), 'utf8')).not.toMatch(/\brequire\(["'`]\.\/client[^"'`/]*\.js["'`]\)/u)
    }
    expect(readFileSync(join(artifactDir, CHUNK), 'utf8')).toContain('function TrajectoryView(')
  })
})
