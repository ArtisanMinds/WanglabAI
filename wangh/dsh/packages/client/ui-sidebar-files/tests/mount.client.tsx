/**
 * Mount the body over a real store instance and a scripted listing.
 *
 * The component reads a handful of its props; the rest of the standard kit is
 * framework-injected and never touched here, so one documented cast keeps the
 * harness to what is actually exercised.
 */
import { useSyncExternalStore } from 'react'
import { render } from '@testing-library/react'
import type { RenderResult } from '@testing-library/react'
import { onTestFinished, vi } from 'vitest'
import type { Mock } from 'vitest'
import type { SessionListState } from '@deepseek-ai/dsh-api-session-controller/client'
import { makeTranslate } from '@deepseek-ai/dsh-client-test-runtime'
import type { SessionId } from '@deepseek-ai/dsh-session/types'
import type { SidebarRightTabActions } from '@deepseek-ai/dsh-client-ui-sidebar-right/client'
import { filesFace } from '../src/client/face.ts'
import type { FilesInjected } from '../src/client/face.ts'
import { FilesBody } from '../src/client/FilesBody.tsx'
import type { FilesBodyProps } from '../src/client/FilesBody.tsx'
import { memoryBook, scriptedSearch } from './search-fixture.client.ts'
import { zh } from '../src/client/locales.ts'
import { createFilesStore } from '../src/client/store.ts'
import { scriptedList } from './scripted-list.client.ts'
import type { ScriptedList } from './scripted-list.client.ts'
import type { PaneId, TabId } from '@deepseek-ai/dsh-client-ui-dockkit/client'

export const SESSION = 's-test' as SessionId
export const ROOT = '/work/app'
export const TAB = 'tab-1' as TabId
export const PANE = 'pane-1' as PaneId
export { mountNavigator } from './navigator-mount.client.tsx'
export type { Mounted } from './navigator-mount.client.tsx'

/** Test-local selector hook over a framework-neutral store instance. */
function hookOf<T>(inst: { subscribe: (fn: () => void) => () => void; getSnapshot: () => T }) {
  return function useSelector<S>(sel: (s: T) => S): S {
    return sel(useSyncExternalStore(inst.subscribe, inst.getSnapshot))
  }
}

/** A live instance of the tree's store, as the framework would mint one per session. */
type FilesStoreInstance = ReturnType<ReturnType<typeof createFilesStore>['create']>

/** The owner's tab actions as recording mocks. */
interface MockedTabActions {
  readonly bindCommands: Mock<SidebarRightTabActions['bindCommands']>
  readonly openResource: Mock<SidebarRightTabActions['openResource']>
  readonly openTab: Mock<SidebarRightTabActions['openTab']>
  readonly close: Mock<SidebarRightTabActions['close']>
}

/** What a spec holds after mounting: the rendered view and every hand on the tree. */
export interface BodyMounted {
  readonly view: RenderResult
  readonly instance: FilesStoreInstance
  readonly script: ScriptedList
  readonly face: FilesInjected
  readonly controller: AbortController
  readonly tabActions: MockedTabActions
  /** Render a fresh body over the same store and face, as a tab switch remounts it. */
  readonly remount: () => RenderResult
  /** Render a fresh body over a new store instance and face, as returning to a released Session binding does. */
  readonly rebind: () => { readonly view: RenderResult; readonly instance: FilesStoreInstance }
}

/** One store instance, one face, one owner share. */
function harness(cwd: string | null, refreshShortcut?: ReturnType<FilesBodyProps['useTabInfo']>['tab']['refreshShortcut']) {
  const script = scriptedList()
  const bindFace = filesFace(script.list, script.watch,
    { getSnapshot: () => () => true, subscribe: () => () => {} },
    () => ({ getSnapshot: () => ({ address: 'sidebar://files', params: undefined, revision: 0 }), subscribe: () => () => {} }), scriptedSearch().search, memoryBook())
  const handle = createFilesStore()
  const instance = handle.create(SESSION)
  const face = bindFace(SESSION, instance, () => () => {})
  const controller = new AbortController()
  onTestFinished(async () => {
    controller.abort()
    await script.dispose()
  })
  const tabActions: MockedTabActions = {
    bindCommands: vi.fn(() => vi.fn()),
    openResource: vi.fn<SidebarRightTabActions['openResource']>(),
    openTab: vi.fn<SidebarRightTabActions['openTab']>(),
    close: vi.fn<SidebarRightTabActions['close']>(),
  }
  const sessions = { byId: cwd === null ? {} : { [SESSION]: { cwd } } } as unknown as SessionListState
  const bind = (next: FilesStoreInstance) => ({
    useStore: hookOf(next),
    actions: next.actions,
    ...bindFace(SESSION, next, () => () => {}),
  })
  const shared = {
    // A page tab's address is the shell's to mint; the body never reads it.
    useTabInfo: () => ({
      sidebar: { expanded: true, fullscreen: false, ready: true },
      panel: { id: PANE, isFloating: false },
      tab: {
        id: TAB, kind: 'files', contentId: 'files', title: zh['type.label'], visible: true,
        navigation: { address: 'files', params: undefined, revision: 1 },
        signal: controller.signal,
        actions: tabActions, refreshShortcut,
      },
    }),
    useWorkspaceLabels: <S,>(select: (value: { embedded: boolean; bySession: Record<string, { root: string; label: string | null }> }) => S) => select({ embedded: false, bySession: {} }),
    renderSlot: () => null,
    renderFactorySlot: () => null,
    sessionId: SESSION,
    useSessions: <S,>(sel: (s: SessionListState) => S) => sel(sessions),
    useStore: hookOf(instance),
    actions: instance.actions,
    ...face,
    t: makeTranslate(zh),
  }
  return { instance, script, face, controller, tabActions, shared, bind, createInstance: () => handle.create(SESSION) }
}

/**
 * Mount the body.
 * @param cwd - the session's working directory as `useSessions` reports it; `null` for a session without one.
 * @param refreshShortcut - effective binding advertised by the tab owner.
 */
export function mountBody(cwd: string | null = ROOT, refreshShortcut?: ReturnType<FilesBodyProps['useTabInfo']>['tab']['refreshShortcut'], overrides: Partial<FilesBodyProps> = {}): BodyMounted {
  const { shared: base, bind, createInstance, ...hands } = harness(cwd, refreshShortcut)
  const draw = (store?: ReturnType<typeof bind>) => {
    const shared = { ...base, ...store }
    return render(<FilesBody {...shared as unknown as FilesBodyProps} {...overrides} />)
  }
  return {
    ...hands,
    view: draw(),
    remount: () => draw(),
    rebind: () => {
      const instance = createInstance()
      return { instance, view: draw(bind(instance)) }
    },
  }
}
