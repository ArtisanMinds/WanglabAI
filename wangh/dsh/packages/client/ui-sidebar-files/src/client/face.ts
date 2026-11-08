/**
 * The tree's asynchronous half: listing directories into the store.
 *
 * The component never awaits anything. It calls `prepare` / `start` / `refresh` / `toggle`, and
 * this face performs the listing and writes the outcome through the store's own
 * actions — the Slot-standard `inject` shape, so the session id is resolved by
 * the framework and the write set stays the store's.
 *
 * The listing itself is bound here to the Client Remote face: the tree keys
 * every level by absolute path and hands the endpoint that same absolute path;
 * the endpoint answers with the directory's workspace-relative path as well,
 * which the tree has no use for and drops.
 *
 * The title prepares only the foreground root listing, without a watch. The
 * body adopts that same bucket and opens its existing directory observation;
 * its watch-ready reread preserves displayed entries. Title and body bindings
 * using the same store actions share one face for that Session generation.
 *
 * One level has one listing in force: asking for a level again — the reload
 * gesture, a directory reopened after a reset — retires the listing still in
 * flight for it, whose settlement then writes nothing. Cleanup rides the owner's
 * `signal`: a request is not made for a record that already ended, and when the
 * record goes away the bucket and the tab's listing bookkeeping are forgotten,
 * so no later settlement writes to it.
 *
 * The store instance lives only as long as its Session binding, which ends when
 * the reader leaves the Session while its tab records stay open. Each tab's last
 * drawn tree is therefore retained beside the per-binding faces, keyed by Session
 * and tab, and seeds the tab again when a later binding starts it at the same
 * root and scope. The latest binding to seed a tab owns it: seeding closes the
 * earlier binding's watches, and only the owning binding's body tree is retained.
 */
import type { TokenSpan } from '@deepseek-ai/dsh-client-ui-conversation/client'
import type { WorkspaceOperations } from './workspace-ops.ts'
import type { ClientRemote, RemoteResult } from '@deepseek-ai/dsh-api-remotes/client'
import type { BoundActions } from '@deepseek-ai/dsh-client-store'
import type { TabId } from '@deepseek-ai/dsh-client-ui-dockkit'
import type { SessionId } from '@deepseek-ai/dsh-session/types'
import type { DirLevel, FilesTabState, createFilesStore } from './store.ts'
import type { WorkspaceFileWatchFrame } from '@deepseek-ai/dsh-api-workspace-files/types'
import { RemoteError } from '@deepseek-ai/dsh-typert-protocol'
import { DirectoryNode } from './directory-node.ts'
export { childPath } from './entry-path.ts'

/**
 * Observe one directory without recursively watching its descendants.
 * @param sessionId - Session owning the directory tree.
 * @param path - absolute directory path.
 * @param signal - node lifetime.
 * @returns readiness and invalidation notifications.
 */
export type WatchWorkspaceDirectory = (sessionId: SessionId, path: string, signal: AbortSignal) => AsyncIterable<'ready' | 'change'>

/**
 * Bind directory observation to the Remote stream supervisor.
 * @param remote - Client Remote with workspace file streams.
 * @returns a watcher that awaits stream disposal when its node ends.
 */
export function createWatch(remote: ClientRemote): WatchWorkspaceDirectory {
  return async function* (sessionId, path, signal) {
    const aborted = (): boolean => signal.aborted
    if (aborted()) return
    const stream = remote.$stream<WorkspaceFileWatchFrame>({
      name: `directory ${path}`,
      open: lifetime => remote.workspaceFiles.changes(sessionId, path, lifetime),
      ended: () => new Error(`Directory watch ended: ${path}`),
    })
    const abort = (): void => { void stream.dispose() }
    signal.addEventListener('abort', abort, { once: true })
    try {
      for await (const item of stream) {
        if (aborted()) return
        if (item.value.kind === 'ready') item.accept()
        yield item.value.kind
      }
    } finally {
      signal.removeEventListener('abort', abort)
      await stream.dispose()
    }
  }
}

/**
 * One directory listing, bound to a Remote face.
 *
 * The session travels with the call because the endpoint resolves the workspace
 * root from it: the same path means different directories in different sessions.
 * A Remote call does not reject — the result carries the failure.
 */
export type ListWorkspaceDirectory = (
  sessionId: SessionId,
  path: string,
  signal: AbortSignal,
) => Promise<RemoteResult<DirLevel>>

/**
 * The slice of the Client Remote face this package calls: the `workspaceFiles`
 * namespace's `list`, exactly as the Host's generated client declares it.
 */
export type WorkspaceFilesListRemote = {
  readonly workspaceFiles: Pick<ClientRemote['workspaceFiles'], 'list'>
}

/**
 * Bind the listing to one Remote face, keeping only what the tree stores.
 * @param remote - the Client Remote face carrying the `workspaceFiles` namespace.
 * @returns the listing the tree's face performs.
 */
export function createList(remote: WorkspaceFilesListRemote): ListWorkspaceDirectory {
  return async (sessionId, path, signal) => {
    const result = await remote.workspaceFiles.list(sessionId, path, signal)
    if (!result.ok) return result
    return { ok: true, value: { entries: result.value.entries, truncated: result.value.truncated } }
  }
}

/** The tree's injected business face, as the body receives it. */
export interface FilesInjected {
  /**
   * Insert a tree reference through the current Session input event.
   * @param path - listed path.
   * @param directory - whether the entry is a folder.
   * @param span - captured input selection.
   * @param label - listed display name, independent of a virtual directory's address.
   * @returns whether the Session input accepted it.
   */
  readonly insertReference?: (path: string, directory: boolean, span: TokenSpan, label?: string) => boolean
  readonly management?: WorkspaceOperations

  /**
   * Prepare only the root listing without opening directory watches.
   * @param tabId - owning tab.
   * @param root - absolute workspace root.
   * @param signal - tab occurrence lifetime.
   * @param preparation - cancels this foreground preparation.
   * @param scope - current embedded folder identity.
   */
  readonly prepare: (tabId: TabId, root: string, signal: AbortSignal, preparation: AbortSignal, scope?: string) => void

  /** Refresh the open directory tree. @param tabId - owning tab. */
  readonly refresh: (tabId: TabId) => void
  /**
   * Rebind a folder-only change without replacing the native Session or Files tab.
   * @param tabId - owning tab.
   * @param scope - current embedded folder identity.
   * @param automatic - retained automatic-refresh preference.
   */
  readonly setScope: (tabId: TabId, scope: string, automatic: boolean) => void
  /** Control automatic rereads without closing watches. @param tabId - owning tab. @param enabled - automatic-refresh setting. */
  readonly setAutoRefresh: (tabId: TabId, enabled: boolean) => void
  /**
   * Adopt this tab's prepared tree and open its root observation once.
   * @param tabId - the tab being drawn.
   * @param root - absolute path of the workspace root.
   * @param signal - the tab record's lifetime.
   * @param scope - current embedded folder identity, when present.
   */
  readonly start: (tabId: TabId, root: string, signal: AbortSignal, scope?: string) => void
  /**
   * List one directory into the store.
   * @param tabId - the tab being drawn.
   * @param path - absolute directory path.
   * @param signal - the tab record's lifetime.
   */
  readonly load: (tabId: TabId, path: string, signal: AbortSignal) => void
  /**
   * Open or collapse one directory, retaining intent during ancestor restoration.
   * @param tabId - the tab being drawn.
   * @param parentPath - the listed parent directory's exact tree key.
   * @param path - absolute directory path.
   * @param expanded - current expansion preferences, including descendants to restore.
   * @param signal - the tab record's lifetime.
   */
  readonly toggle: (tabId: TabId, parentPath: string, path: string, expanded: readonly string[], signal: AbortSignal) => void
  /**
   * Keep the tree a body last drew, for a later binding of the same Session.
   * Does nothing once the tab record ended or a later binding seeded the tab.
   * @param tabId - the tab being drawn.
   * @param tree - the tab's tree, with the body's final scroll offset.
   */
  readonly retain: (tabId: TabId, tree: FilesTabState) => void
}

/** The binding that last seeded one open tab and, once its body unmounted, that body's tree. */
interface RetainedTab {
  /** The owning binding's root record. */
  readonly owner: object
  /** Closes the owning binding's watches and detaches its tab-close cleanup. */
  readonly retire: () => void
  tree?: FilesTabState
}

/**
 * Bind the tree's face to one directory listing.
 * @param list - the bound `workspaceFiles.list` call.
 * @param watch - target-scoped directory observation.
 * @returns the Slot `inject` factory: session and bound actions in, face out.
 */
export function filesFace(
  list: ListWorkspaceDirectory,
  watch: WatchWorkspaceDirectory,
): (sessionId: SessionId, actions: BoundActions<ReturnType<typeof createFilesStore>>) => FilesInjected {
  const faces = new WeakMap<BoundActions<ReturnType<typeof createFilesStore>>, FilesInjected>()
  const retained = new Map<SessionId, Map<TabId, RetainedTab>>()
  return (
    sessionId: SessionId,
    actions: BoundActions<ReturnType<typeof createFilesStore>>,
  ): FilesInjected => {
    const existing = faces.get(actions)
    if (existing !== undefined) return existing
    /** Per tab, per absolute path: the listing generation a settlement must match; the latest request wins. */
    const generations = new Map<TabId, Map<string, number>>()
    let listingSequence = 0
    type Root = {
      readonly path: string
      readonly signal: AbortSignal
      readonly controller: AbortController
      readonly lifetime: AbortSignal
      readonly release: () => void
      readonly scope?: string
      /** Expanded directories of a retained tree, reopened with the root observation. */
      readonly restore?: readonly string[]
      node?: DirectoryNode
      automatic: boolean
      prepared: boolean
      preparing?: { readonly signal: AbortSignal; readonly task: Promise<DirLevel | undefined> }
    }
    const roots = new Map<TabId, Root>()
    const nextGeneration = (tabId: TabId, path: string): number => {
      const byPath = generations.get(tabId) ?? new Map<string, number>()
      generations.set(tabId, byPath)
      const generation = ++listingSequence
      byPath.set(path, generation)
      return generation
    }
    const load = async (tabId: TabId, path: string, signal: AbortSignal): Promise<DirLevel | undefined> => {
      if (signal.aborted) return
      const generation = nextGeneration(tabId, path)
      actions.loading(tabId, path)
      return list(sessionId, path, signal).then((result) => {
        // A newer listing of this level was asked for since, or the record is
        // gone and its bookkeeping with it: nothing left for this one to write.
        if (signal.aborted || generations.get(tabId)?.get(path) !== generation) return
        if (result.ok) actions.loaded(tabId, path, result.value)
        else actions.failed(tabId, path, result.error)
        return result.ok ? result.value : undefined
      })
    }
    const retire = (tabId: TabId, root: Root): void => {
      root.signal.removeEventListener('abort', root.release)
      root.controller.abort()
      void root.node?.close()
      if (roots.get(tabId) === root) {
        roots.delete(tabId)
        generations.delete(tabId)
      }
    }
    const seed = (tabId: TabId, path: string, signal: AbortSignal, scope?: string): Root => {
      const current = roots.get(tabId)
      if (current !== undefined && current.path === path && current.signal === signal && current.scope === scope) return current
      if (current !== undefined) retire(tabId, current)
      let tabs = retained.get(sessionId)
      if (tabs === undefined) retained.set(sessionId, tabs = new Map<TabId, RetainedTab>())
      const owned = tabs
      const previous = owned.get(tabId)
      // An earlier binding's watches and tab-close cleanup belong to a released store.
      if (previous !== undefined && previous.owner !== current) previous.retire()
      const tree = current === undefined && previous?.tree?.root === path && previous.tree.scope === scope
        ? previous.tree : undefined
      const controller = new AbortController()
      const root: Root = {
        path, signal, controller, lifetime: AbortSignal.any([signal, controller.signal]),
        ...(scope === undefined ? {} : { scope }),
        ...(tree === undefined ? {} : { restore: tree.expanded }),
        automatic: tree?.autoRefresh ?? (current?.path === path && current.signal === signal ? current.automatic : true),
        prepared: false,
        release: () => {
          if (roots.get(tabId) !== root) return
          retire(tabId, root)
          if (owned.get(tabId)?.owner === root) owned.delete(tabId)
          if (owned.size === 0 && retained.get(sessionId) === owned) retained.delete(sessionId)
          actions.forget(tabId)
        },
      }
      roots.set(tabId, root)
      signal.addEventListener('abort', root.release, { once: true })
      owned.set(tabId, { owner: root, retire: () => { retire(tabId, root) } })
      if (current?.path === path && current.signal === signal) actions.scoped(tabId, scope)
      else if (tree !== undefined) actions.restore(tabId, tree)
      else actions.start(tabId, path, scope)
      return root
    }
    const openRoot = (tabId: TabId, root: Root): DirectoryNode => {
      if (root.node !== undefined) return root.node
      const node = new DirectoryNode(root.path,
        (path, lifetime) => load(tabId, path, lifetime),
        (path, lifetime) => watch(sessionId, path, lifetime),
        (path, error) => {
          if (!root.lifetime.aborted) actions.failed(tabId, path, new RemoteError('gateway/internal', error instanceof Error ? error.message : String(error), {}))
        }, root.lifetime, root.restore,
      )
      root.node = node
      node.setAutomatic(root.automatic)
      return node.open()
    }
    const face: FilesInjected = {
      prepare(tabId, path, signal, preparation, scope) {
        if (signal.aborted || preparation.aborted) return
        const current = roots.get(tabId)
        const observed = current?.node !== undefined && current.signal === signal
        const root = seed(tabId, path, signal, scope)
        if (observed) openRoot(tabId, root)
        if (root.node !== undefined || root.prepared || (root.preparing !== undefined && !root.preparing.signal.aborted)) return
        const lifetime = AbortSignal.any([root.lifetime, preparation])
        const task = load(tabId, path, lifetime)
        const pending = { signal: lifetime, task }
        root.preparing = pending
        void task.then((level) => {
          if (!lifetime.aborted && level !== undefined && roots.get(tabId) === root) root.prepared = true
          if (root.preparing === pending) delete root.preparing
        })
      },
      refresh: (tabId) => { void roots.get(tabId)?.node?.refreshTree() },
      setScope(tabId, scope, automatic) {
        const current = roots.get(tabId)
        if (current === undefined || current.signal.aborted || current.scope === scope) return
        const observed = current.node !== undefined
        const root = seed(tabId, current.path, current.signal, scope)
        root.automatic = automatic
        if (observed) openRoot(tabId, root)
      },
      setAutoRefresh: (tabId, enabled) => {
        actions.autoRefresh(tabId, enabled)
        const root = roots.get(tabId)
        if (root === undefined) return
        root.automatic = enabled
        root.node?.setAutomatic(enabled)
      },
      start(tabId, root, signal, scope) {
        if (signal.aborted) return
        openRoot(tabId, seed(tabId, root, signal, scope))
      },
      load: (tabId, path, signal) => { void load(tabId, path, signal) },
      retain(tabId, tree) {
        const tab = retained.get(sessionId)?.get(tabId)
        if (tab !== undefined && roots.get(tabId) === tab.owner) tab.tree = tree
      },
      toggle(tabId, parentPath, path, expanded, signal) {
        if (signal.aborted) return
        const root = roots.get(tabId)?.node
        if (root === undefined) return
        const parent = root.find(parentPath)
        if (parent === undefined && !expanded.includes(parentPath)) return
        const collapsing = expanded.includes(path)
        const next = collapsing ? expanded.filter(value => value !== path) : [...expanded, path]
        root.setExpanded(next)
        if (collapsing) void parent?.collapse(path)
        else parent?.expand(path, next)
        actions.toggled(tabId, path)
      },
    }
    faces.set(actions, face)
    return face
  }
}
