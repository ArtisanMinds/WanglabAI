import { hostDraftInsertion, hostImageFile, hostPassageReference, appendedDraftContext, type HostDraftInsertion } from './input/host-draft.ts'
import type {} from '@deepseek-ai/dsh-client-ui-context-menu/client'
/** Registers the target-neutral Conversation assembly, shell, input, and docks. */
import type {} from '@deepseek-ai/dsh-client-product-analytics/client'
import type { Context } from '@deepseek-ai/cordis'
import type { SyncedConfig } from '@deepseek-ai/dsh-client-config/types'
import type { ConversationConfig } from '../types.ts'
import type { ISessions, SessionBinding } from '@deepseek-ai/dsh-api-session-controller/client'
import { IconPaperclipOutlineRegular } from '@deepseek-ai/dsh-client-ui-primitives/client'
import { createSnapshotStore, type BoundActions } from '@deepseek-ai/dsh-client-store'
import { dshEmbedded, dshEmbeddedLibraryConversation, dshReadOnly } from '@deepseek-ai/dsh-client-connection/embed'
import { resolveSlotLabel } from '@deepseek-ai/dsh-client-ui-slots/client'
import type { SessionId } from '@deepseek-ai/dsh-session/types'
// Type-only service and declaration merges used by this assembly.
import type {} from '@deepseek-ai/dsh-client-locale/client'
import type {} from '@deepseek-ai/dsh-client-ui-renderer/client'
import type {} from '@deepseek-ai/dsh-client-ui-session/client'
import type {} from '@deepseek-ai/dsh-client-ui-session-status/client'
import type {} from '@deepseek-ai/dsh-client-ui-settings/client'
import type { ShortcutCommandId, ShortcutFixedCommand } from '@deepseek-ai/dsh-client-shortcuts/client'
import { UiConversation } from './conversation/assembly.ts'
import { UserText, PlainUserText, SessionReference } from './user-text/UserText.tsx'
import { sessionReferenceRule } from './user-text/session-reference-rule.ts'
import { collapseWhitespaceRule, trimWhitespaceRule } from './user-text/whitespace-rules.ts'
import type { ConversationFocus, ConversationFocusKind, ViewTab } from './contract/views.ts'
import { inputBarChildren } from './contract/slots.ts'
import type {
  ComposerBarInjected, ConversationInjected, ConversationMainInjected, ConversationSessionHeaderInjected, ConversationShellInjected,
  ConversationSessionInjected, DraftFileUploads, UserTextInjected,
} from './contract/slots.ts'
import type { InputNotice } from './contract/input.ts'
import type { ReferenceInsert } from './contract/draft-editor.ts'
import { createConversationStore, readConversationViewPreference } from './stores.ts'
import { formatFileMention } from '@deepseek-ai/dsh-file-reference/grammar'
import { workspaceTitleOf } from '@deepseek-ai/dsh-util-workspace-path'
import { ConversationController, UnsupportedImageMediaTypeError, isImageMediaType } from './service.ts'
import type { IConversation } from './service.ts'
import { ComposerBlockRegistry } from './input/blocks.ts'
import type { ComposerBlock } from './contract/composer-blocks.ts'
import { InputHub } from './input/hub.ts'
import { createComposerFileIntake } from './input/file-intake.ts'
import { ComposerSubmissionPolicy } from './input/submission-policy.ts'
import { queueDockEntry } from './queue/QueueDock.tsx'
import { EnterBehaviorRow } from './settings/EnterBehaviorRow.tsx'
import type { EnterBehaviorRowInjected } from './settings/EnterBehaviorRow.tsx'
import { ConversationRoot } from './skeleton/ConversationRoot.tsx'
import { ConversationContent } from './skeleton/ConversationContent.tsx'
import { ConversationPanel } from './skeleton/ConversationPanel.tsx'
import { ConversationHeader } from './skeleton/ConversationHeader.tsx'
import { ConversationSession, ConversationSessionHeader } from './skeleton/ConversationSession.tsx'
import { ExtensionControl, type ExtensionControlInjected } from './skeleton/ExtensionControl.tsx'
import { InputBar } from './skeleton/InputBar.tsx'
import { todoDockEntry } from './skeleton/TodoPanel.tsx'
import { installStopShortcut } from './stop-shortcut.ts'
import { installEmbeddedEditDraft } from './embedded-edit-draft.ts'
import { installEmbeddedWorkspace } from './embedded-workspace.ts'
import { EmbeddedWorkspaceSeat, type EmbeddedWorkspaceInjected } from './skeleton/EmbeddedWorkspaceSeat.tsx'
import { TRAJECTORY_VIEW_ID, resolveActiveView } from './view-selection.ts'
import { createViewPins } from './view-pins.ts'
import { en, ja, es, fr, de, ru, pt, NS, zh, type ConversationKey } from './locales.ts'
import { CONVERSATION_SETTINGS_NAMESPACE, type ConversationSettings } from '../submission-settings.ts'

declare module '@deepseek-ai/dsh-client-ui-slots/client' {
  interface LocaleNamespaceMap {
    /** Conversation shell, composer, queue, and dock copy. */
    conversation: ConversationKey
  }
}

/**
 * Services required by the Conversation plugin. `uiSession.sessionStatus` provides the `useSessionStatus` hook the
 * Conversation shell renders with, and `uiResponsive` provides the input bar's `useMobile`, so the plugin unloads and
 * reloads with them.
 */
export const inject = [
  'slots', 'sessions', 'fileUpload', 'uiSession', 'uiSession.sessionStatus', 'uiWorkspace', 'locale', 'configForms', 'remote', 'remote.session',
  'uiResponsive',
]


// Stable no-session sources keep the renderer's observable-hook cache and
// hook order unchanged across current-Session transitions.
const ABSENT_NOTICES = {
  getSnapshot: (): InputNotice | null => null,
  subscribe: () => () => {},
}
const ABSENT_BLOCK = {
  getSnapshot: (): ComposerBlock | undefined => undefined,
  subscribe: () => () => {},
}
const EMPTY_LEXICON: ReadonlyMap<'/' | '@', readonly string[]> = new Map()
const ABSENT_LEXICON = {
  getSnapshot: () => EMPTY_LEXICON,
  subscribe: () => () => {},
}
const ABSENT_MENU_LAUNCHER = {
  getSnapshot: (): string | null => null,
  subscribe: () => () => {},
}
const EMPTY_FILE_UPLOADS: DraftFileUploads = {}
const ABSENT_FILE_UPLOADS = {
  getSnapshot: () => EMPTY_FILE_UPLOADS,
  subscribe: () => () => {},
}

/**
 * Browser-shell bridge reporting the harness-host path of a picked file. The
 * Desktop preload exposes it on the application document; a served Web page
 * has none, so every non-image file uploads there.
 */
interface HostPathBridge {
  /** Absolute harness-host path of one picked file, or empty when the shell has none for it. */
  pathFor(file: File): string
}

/** The shell-installed bridge, when this document runs inside the Desktop application. */
function hostPathBridge(): HostPathBridge | undefined {
  return (globalThis as { __DSH_HOST_PATHS__?: HostPathBridge }).__DSH_HOST_PATHS__
}

interface WorkspaceNavigation {
  mainRendered(sessionId: SessionId): void
  openSession(sessionId: SessionId): void
  openWorkspace(
    workspaceId: Parameters<ConversationShellInjected['openWorkspace']>[0],
    beforeOpen: (sessionId: SessionId) => void,
  ): Promise<void>
}

/** Action registration used by the composer without importing its command-UI consumer. */
interface FileCommandRegistry {
  register(contribution: {
    name: string
    label(): string
    icon: typeof IconPaperclipOutlineRegular
    available(session: { sessionId: SessionId }): boolean
    ui: { kind: 'action'; run(session: { sessionId: SessionId }): void }
  }): () => void
}

/** Resolve the session-scoped Conversation action face, failing loud. */
function scopedConversation(sessions: ISessions, id: SessionId): IConversation {
  const scoped = sessions.scope(id)
  if (scoped === undefined) throw new Error(`ui-conversation: session "${id}" resolved no scope`)
  const conversation = scoped.get('conversation')
  if (conversation === undefined) {
    throw new Error('ui-conversation: conversation service unavailable through the session scope')
  }
  return conversation
}

/** Resolve package-internal attachment operations from the public service. */
function concreteConversation(ctx: Context): ConversationController {
  const conversation = ctx.get('conversation') as ConversationController | undefined
  if (conversation === undefined) throw new Error('ui-conversation: conversation service unavailable')
  return conversation
}

/**
 * Mount the Conversation core and target-neutral presentation.
 * @param ctx - Client root context.
 * @param config - Host-synced live configuration.
 */
export function apply(ctx: Context, config: SyncedConfig<ConversationConfig>): void {
  const sessions = ctx.sessions
  const slots = ctx.slots
  const fileUploadLimit = config.maxConcurrentFileUploads
  const workspaceNavigation = ctx.get('uiWorkspace') as WorkspaceNavigation
  const uiConversation = new UiConversation(ctx, sessions)
  uiConversation.userText.register(sessionReferenceRule)
  uiConversation.userText.register(collapseWhitespaceRule)
  uiConversation.userText.register(trimWhitespaceRule)
  slots.registerFactory({
    name: 'conversation.user.text',
    scope: 'session',
    inline: true,
    children: {
      'conversation.user.text.node': { kind: 'keyed', scope: 'session', inline: true },
    },
    inject: (): UserTextInjected => ({
      hooks: {
        userTextRevision: {
          getSnapshot: () => uiConversation.userText.getSnapshot(),
          subscribe: listener => uiConversation.userText.subscribe(listener),
        },
      },
      createUserTextEvaluator: () => uiConversation.userText.createEvaluator(),
      reportTransformFailure: (error) => { console.error('[ui-conversation] user-text transformation failed:', error) },
    }),
  }, UserText)
  slots.inject('conversation.user.text.node', function* () {
    yield slots.register({ name: 'conversation.user.text.node', key: 'text', priority: 100 }, PlainUserText)
    yield slots.register({ name: 'conversation.user.text.node', key: 'session', priority: 100 }, SessionReference)
  })

  ctx.effect(() => ctx.locale.register(NS, { zh, en, ja, es, fr, de, ru, pt }), 'ui-conversation: dictionaries')
  const t = ctx.locale.bind(NS)
  if (dshEmbedded() && !dshReadOnly()) {
    const folders = installEmbeddedWorkspace(ctx, () => t('workspace.bindingFailed'))
    // A Library paper conversation stays in the paper's own folder.
    if (!dshEmbeddedLibraryConversation()) slots.inject('conversation.hero.workspace', () => slots.register({
      name: 'conversation.hero.workspace', locale: NS,
      inject: (): EmbeddedWorkspaceInjected => ({
        hooks: { folderBinding: folders.state }, selectFolder: folders.select, createFolder: folders.create,
        listSubdirectories: folders.subdirectories, selectSubdirectory: folders.selectSubdirectory,
      }),
    }, EmbeddedWorkspaceSeat))
  }
  const conversationStore = createConversationStore()
  const submissionPolicy = new ComposerSubmissionPolicy(
    ctx.configForms.get<ConversationSettings>(CONVERSATION_SETTINGS_NAMESPACE),
  )

  ctx.effect(() => () => { submissionPolicy.dispose() })

  ctx.slots.inject('settings.general.group.interaction.item', () => ctx.slots.register({
    name: 'settings.general.group.interaction.item',
    id: 'composer-enter',
    order: 0,
    locale: NS,
    inject: (): EnterBehaviorRowInjected => ({
      hooks: { busyEnter: submissionPolicy.busyEnter },
      setBusyEnter: (behavior) => { submissionPolicy.setBusyEnter(behavior) },
    }),
  }, EnterBehaviorRow))

  const viewTabs = (): ViewTab[] => {
    const tabs: ViewTab[] = []
    for (const entry of slots.entries('conversation.view')) {
      /* v8 ignore next -- list registration validates id at load. */
      if (entry.options.id === undefined) continue
      if (!dshEmbedded() && !ctx.configForms.developerTools.enabled.getSnapshot() && entry.options.id === TRAJECTORY_VIEW_ID) continue
      tabs.push({
        id: entry.options.id,
        label: resolveSlotLabel(entry.options.label) ?? entry.options.id,
      })
    }
    return tabs
  }
  const activateView = (sessionId: SessionId, preferred: string | null): void => {
    const active = resolveActiveView(viewTabs(), preferred)
    if (active !== undefined) uiConversation.binding(sessionId).activate(active.id)
  }
  const restoreView = (sessionId: SessionId): void => {
    activateView(sessionId, readConversationViewPreference(sessionId))
  }
  const conversationViews = createSnapshotStore<readonly ViewTab[]>(viewTabs())
  const viewPins = createViewPins()
  const viewActions = {
    getSnapshot: () => slots.entriesOfSlot('conversation.session.header.views.actions').length > 0,
    subscribe: (listener: () => void) => slots.subscribe('conversation.session.header.views.actions', listener),
  }
  const bindings = new Set<SessionBinding>()
  const trackedBindings = new WeakSet<SessionBinding>()
  const trackBinding = (binding: SessionBinding): void => {
    if (trackedBindings.has(binding)) return
    trackedBindings.add(binding)
    bindings.add(binding)
    binding.ctx.effect(() => () => { bindings.delete(binding) }, 'ui-conversation: active Provider binding')
  }
  const refreshViews = (): void => {
    const current = conversationViews.getSnapshot()
    const next = viewTabs()
    const unchanged = current.length === next.length
      && current.every((tab, index) => {
        const candidate = next.at(index)
        return candidate !== undefined && tab.id === candidate.id && tab.label === candidate.label
      })
    if (!unchanged) conversationViews.set(next)
    for (const binding of bindings) restoreView(binding.sessionId)
  }
  ctx.effect(() => {
    const disposeViews = slots.subscribe('conversation.view', refreshViews)
    const disposeLocale = ctx.locale.subscribe(refreshViews)
    const disposeDeveloperTools = ctx.configForms.developerTools.enabled.subscribe(refreshViews)
    return () => {
      disposeDeveloperTools()
      disposeLocale()
      disposeViews()
    }
  }, 'ui-conversation: View selection')

  const stop = (sessionId: SessionId): void => {
    scopedConversation(sessions, sessionId).cancel().catch((_error: unknown) => {
      // Stop failure is published through Session promptError.
    })
  }
  const stopShortcut = createSnapshotStore<readonly string[]>([])
  ctx.inject(['shortcuts'], (scope) => {
    const fixedInputs: readonly ShortcutFixedCommand[] = [
      { id: 'fixed.send' as ShortcutCommandId, label: () => t('input.send'), keys: ['Enter'],
        bindings: [{ code: 'Enter', modifiers: [] }], group: 'input' },
      { id: 'fixed.newline' as ShortcutCommandId, label: () => t('shortcut.newline'),
        keys: scope.shortcuts.describeBinding({ code: 'Enter', modifiers: ['shift'] }).keys,
        bindings: [{ code: 'Enter', modifiers: ['shift'] }], group: 'input' },
      { id: 'fixed.complementary' as ShortcutCommandId, label: () => t('shortcut.complementary'),
        keys: scope.shortcuts.describeBinding({ code: 'Enter', modifiers: ['primary'] }).keys,
        bindings: [{ code: 'Enter', modifiers: ['control'] }, { code: 'Enter', modifiers: ['meta'] }], group: 'input' },
      { id: 'fixed.mention' as ShortcutCommandId, label: () => t('shortcut.mention'), keys: ['@'],
        bindings: [{ code: 'Digit2', modifiers: ['shift'] }], group: 'input' },
    ]
    for (const command of fixedInputs) {
      scope.effect(() => scope.shortcuts.registerFixed(command), `ui-conversation: ${command.id}`)
    }
    scope.effect(() => installStopShortcut(
      scope.shortcuts, sessions, binding => uiConversation.binding(binding).openTurn, ctx.uiSession, stop,
    ), 'ui-conversation: fixed stop input')
    scope.effect(() => {
      const command: ShortcutFixedCommand = {
        id: 'response.stop' as ShortcutCommandId, label: () => t('input.stop'), keys: ['Esc', 'Esc'], bindings: [{ code: 'Escape', modifiers: [] }], group: 'input',
      }
      const dispose = scope.shortcuts.registerFixed(command)
      stopShortcut.set(command.keys)
      return () => { stopShortcut.set([]); dispose() }
    }, 'ui-conversation: fixed stop reference')
  })

  const inputHub = new InputHub(ctx, t)
  const composerBlocks = new ComposerBlockRegistry()
  const editedDraft = installEmbeddedEditDraft({
    capture: (sessionId) => {
      if (sessions.binding(sessionId) === undefined) return undefined
      const shell = inputHub.shell(sessionId)
      return { draft: shell.draftSnapshot,
        files: concreteConversation(ctx).resolveDraftAttachments(shell.snapshot.attachmentIds).map(attachment => attachment.file) }
    },
    restore: (sessionId, content) => {
      const shell = inputHub.shell(sessionId)
      const drafts = concreteConversation(ctx).createDrafts(sessionId, content.files, sessions.binding(sessionId)!.session.getSnapshot().subagent === null)
      shell.setDraft(content.draft)
      shell.addAttachments(drafts.map(draft => draft.id))
    },
  })
  ctx.effect(() => () => { editedDraft.dispose() }, 'ui-conversation: edited message draft carry')

  ctx.inject(['commandUi'], (scope) => {
    const commands = scope.get('commandUi') as FileCommandRegistry
    scope.effect(() => commands.register({
      name: 'file',
      label: () => t('input.file'),
      icon: IconPaperclipOutlineRegular,
      available: session => inputHub.canPickFiles(session.sessionId),
      ui: { kind: 'action', run: (session) => { inputHub.pickFiles(session.sessionId) } },
    }), 'ui-conversation: File action')
  })

  // Conversation assembly and input share the Session binding lifecycle. The
  // source roster is installed before any consuming Slot entry.
  ctx.uiSession.provide({
    hooks: ['conversation', 'input'],
    props: ['inputActions'],
    resolve: (binding) => {
      trackBinding(binding)
      const shell = inputHub.shellFor(binding)
      editedDraft.restore(binding.sessionId)
      const conversation = uiConversation.binding(binding)
      restoreView(binding.sessionId)
      return {
        hooks: {
          conversation: conversation.snapshot,
          input: shell.state,
        },
        props: { inputActions: shell.actions },
      }
    },
  })

  const shellInjected: ConversationShellInjected = {
    openWorkspace: (workspaceId, adopt) => workspaceNavigation.openWorkspace(workspaceId, adopt),
  }

  const registerConversationRoot = () => slots.register({
    name: 'main.conversation',
    children: {
      'conversation.header': { kind: 'single', scope: 'session-maybe' },
    },
    inject: (sessionId: SessionId | undefined): ConversationMainInjected => ({
      mainRendered: () => {
        if (sessionId !== undefined) workspaceNavigation.mainRendered(sessionId)
      },
    }),
  }, ConversationRoot)

  const registerConversationContent = () => slots.registerFactory({
    name: 'conversation.content',
    scope: 'session-maybe',
    locale: NS,
    children: {
      'conversation.session': { kind: 'single', scope: 'session' },
      'conversation.composer': { kind: 'chain', scope: 'session' },
      'conversation.composer.bar': { kind: 'single', scope: 'session-maybe' },
      'conversation.input.dock': { kind: 'list', scope: 'session' },
      'conversation.hero.frame': { kind: 'hoc', scope: 'root' },
      'conversation.hero.brand.mark': { kind: 'single', scope: 'root' },
      'conversation.hero.headline': { kind: 'hoc', scope: 'root', inline: true },
      'conversation.hero.workspace': { kind: 'single', scope: 'root' },
      'conversation.hero.agentPreset': { kind: 'single', scope: 'session-maybe' },
      'conversation.hero.options': { kind: 'list', scope: 'session' },
    },
    slots: {
      views: { scope: 'session' },
      widthControls: { scope: 'root' },
    },
    inject: (sessionId: SessionId | undefined): ConversationInjected => ({
      hooks: {
        composerBlock: sessionId === undefined ? ABSENT_BLOCK : composerBlocks.storeFor(sessionId),
      },
      moveDraft: (nextId) => {
        if (sessionId !== undefined && nextId !== sessionId) {
          const from = inputHub.shell(sessionId)
          // A draft with a submission in flight stays with the Session that is admitting it.
          if (from.snapshot.phase !== 'plain' && from.snapshot.phase !== 'claimed') return
          const draft = from.draftSnapshot
          const attachmentIds = from.snapshot.attachmentIds
          const next = inputHub.shell(nextId)
          if (attachmentIds.length === 0 || next.addAttachments(attachmentIds)) {
            const binding = sessions.binding(nextId)
            if (binding === undefined) {
              throw new Error(`ui-conversation: session "${nextId}" resolved no binding`)
            }
            // The same rule as intake: only an ordinary Session stages image uploads.
            const ordinary = binding.session.getSnapshot().subagent === null
            concreteConversation(ctx).rebindDraftFiles(nextId, attachmentIds, ordinary)
            if (draft.text !== '') {
              next.setDraft(draft)
              from.setDraft('')
            }
            if (attachmentIds.length > 0) {
              for (const id of attachmentIds) from.removeAttachment(id)
            }
          }
        }
      },
    }),
  }, ConversationContent)

  const registerConversationSession = () => slots.register({
    name: 'conversation.session',
    children: {
      'conversation.view': { kind: 'list', scope: 'session' },
    },
    store: conversationStore,
    inject: (sessionId: SessionId, actions: BoundActions<typeof conversationStore>): ConversationSessionInjected => {
      const openView = (view: string, focus: ConversationFocus): void => {
        if (!viewTabs().some(tab => tab.id === view)) return
        const definition = uiConversation.views.entries().find(entry => entry.target === view)
        if (definition?.accepts?.includes(focus.kind) !== true) return
        activateView(sessionId, view)
        actions.openView(view, focus)
      }
      const inspectionTarget = (kind: ConversationFocusKind) => uiConversation.views.entries().find(definition =>
        definition.accepts?.includes(kind) === true
        && conversationViews.getSnapshot().some(view => view.id === definition.target),
      )
      const inspect = (focus: ConversationFocus): void => {
        const target = inspectionTarget(focus.kind)
        if (target !== undefined) openView(target.target, focus)
      }
      const inspectCall = (callId: string): void => { inspect({ kind: 'tool-call', callId }) }
      const inspectRequest = (turn: number, step: number): void => { inspect({ kind: 'request', turn, step }) }
      const subscribeInspection = (listener: () => void): () => void => {
        const disposeViews = conversationViews.subscribe(listener)
        const disposeDefinitions = uiConversation.views.subscribe(listener)
        return () => { disposeViews(); disposeDefinitions() }
      }
      return {
        hooks: {
          conversationViews,
          inspectCall: {
            getSnapshot: () => inspectionTarget('tool-call') === undefined ? undefined : inspectCall,
            subscribe: subscribeInspection,
          },
          inspectRequest: {
            getSnapshot: () => inspectionTarget('request') === undefined ? undefined : inspectRequest,
            subscribe: subscribeInspection,
          },
        },
        bindDraftPersistence: write => inputHub.shell(sessionId).bindDraftPersistence(write),
        openView,
      }
    },
  }, ConversationSession)

  const registerHeader = () => slots.register({
    name: 'conversation.header',
    children: {
      'conversation.header.leading': { kind: 'single', scope: 'root' },
      'conversation.session.header': { kind: 'single', scope: 'session' },
    },
  }, ConversationHeader)

  const registerSessionHeader = () => slots.register({
    name: 'conversation.session.header',
    locale: NS,
    children: {
      'conversation.session.header.lineage': { kind: 'single', scope: 'session' },
      'conversation.session.header.actions': { kind: 'list', scope: 'session' },
      'conversation.session.header.utilities': { kind: 'list', scope: 'session' },
      'conversation.session.header.corner': { kind: 'single', scope: 'session' },
      'conversation.session.header.views.actions': { kind: 'list', scope: 'root' },
    },
    store: conversationStore,
    inject: (sessionId: SessionId, actions: BoundActions<typeof conversationStore>): ConversationSessionHeaderInjected => ({
      hooks: { conversationViews, entryPins: viewPins.unpinned, entryActions: viewActions },
      setPinned: viewPins.setPinned,
      open: (id) => { workspaceNavigation.openSession(id) },
      selectView: (view) => {
        activateView(sessionId, view)
        actions.setView(view)
      },
    }),
  }, ConversationSessionHeader)

  /** Attach browser files to one Session's composer draft. @returns a localized refusal, or null once attached. */
  const addComposerFiles = (sessionId: SessionId, files: readonly File[], directories: ReadonlySet<File> = new Set(),
    contextReferences: readonly ReferenceInsert[] = []): string | null => {
    const conversation = concreteConversation(ctx)
    const shell = inputHub.shell(sessionId)
    const bridge = hostPathBridge()
    if (sessions.binding(sessionId) === undefined) return t('file.sessionUnavailable')
    const { phase } = shell.snapshot
    if (phase === 'adjudicating' || phase === 'submitting' || phase === 'sending') {
      return t('attachment.dropBlocked')
    }
    if ((globalThis as { __DSH_EMBEDDED__?: boolean }).__DSH_EMBEDDED__ === true) {
      const current = conversation.resolveDraftAttachments(shell.snapshot.attachmentIds)
      if (current.length + files.length > 20) return t('file.tooMany', { count: 20 })
      if (files.some(file => file.size > 50 * 1024 * 1024)) return t('file.tooLarge', { size: '50 MB' })
    }
    const uploads: File[] = []
    const references: ReferenceInsert[] = [...contextReferences]
    for (const file of files) {
      const directory = directories.has(file)
      if (bridge === undefined && directory) return t('attachment.directoryDesktopOnly')
      const path = bridge?.pathFor(file) ?? ''
      if (directory && path === '') return t('attachment.pathUnavailable')
      if (path === '' || (!directory && isImageMediaType(file.type))) {
        uploads.push(file)
        continue
      }
      // A completed directory chip needs closed quotes; the directory grammar keeps them open for drill.
      const mention = formatFileMention({ path: directory ? `${path}/` : path, kind: 'file' }, false)
      if (mention === undefined) return t('attachment.pathUnsupported')
      const label = workspaceTitleOf(path) || file.name
      references.push({
        source: 'reference', ref: mention, label: directory ? `${label}/` : label,
        appearance: directory ? 'folder' : 'file', clipboardText: mention,
      })
    }
    try {
      // The Host stages uploads for ordinary Sessions only; a subagent continuation's images travel inline.
      const ordinary = sessions.binding(sessionId)?.session.getSnapshot().subagent === null
      const drafts = conversation.createDrafts(sessionId, uploads, ordinary)
      if (!shell.addFiles(references, drafts.map(draft => draft.id))) {
        conversation.releaseDraftAttachments(drafts)
        return t('attachment.dropBlocked')
      }
      return null
    } catch (error: unknown) {
      if (error instanceof UnsupportedImageMediaTypeError) return t('image.unsupportedType')
      return error instanceof Error ? error.message : String(error)
    }
  }

  const fileIntake = createComposerFileIntake()
  const registerComposerBar = () => slots.register({
    name: 'conversation.composer.bar',
    locale: NS,
    children: inputBarChildren,
    inject: (sessionId: SessionId | undefined): ComposerBarInjected => {
      if (sessionId === undefined) {
        return {
          registerFileIntake: fileIntake,
          keyboard: undefined,
          addFiles: undefined,
          removeAttachment: undefined,
          resolveDraftAttachments: undefined,
          retryFileUpload: undefined,
          toggleCommandMenu: undefined,
          stop: undefined,
          retry: undefined,
          hooks: {
            stopShortcut,
            newlinePreferences: ctx.configForms.embeddedPreferences,
            busyEnter: submissionPolicy.busyEnter,
            fileUploads: ABSENT_FILE_UPLOADS,
            notices: ABSENT_NOTICES,
            lexicon: ABSENT_LEXICON,
            menuLauncher: ABSENT_MENU_LAUNCHER,
          },
        }
      }
      const conversation = concreteConversation(ctx)
      const shell = inputHub.shell(sessionId)
      const inputTriggers = inputHub.inputTriggers(sessionId)
      return {
        registerFileIntake: fileIntake,
        keyboard: shell,
        preferences: () => ctx.configForms.embeddedPreferences.getSnapshot(),
        addFiles: (files, directories) => addComposerFiles(sessionId, files, directories),
        removeAttachment: (id) => {
          if (shell.removeAttachment(id)) conversation.releaseDraftAttachment(id)
        },
        resolveDraftAttachments: ids => conversation.resolveDraftAttachments(ids),
        retryFileUpload: (id) => {
          if (sessions.binding(sessionId) !== undefined) conversation.retryFileUpload(sessionId, id)
        },
        toggleCommandMenu: inputTriggers === undefined
          ? undefined
          : (selection) => {
            shell.dismissPopup()
            const snapshot = shell.snapshot
            inputTriggers.toggleSource('command', {
              trigger: '/',
              query: '',
              quoted: false,
              position: snapshot.draft.slice(0, selection.start).trim() === '' ? 'leading' : 'inline',
              span: { ...selection, draftRev: snapshot.draftRev },
            })
          },
        stop: () => { stop(sessionId) },
        compact: async () => {
          const session = sessions.binding(sessionId)?.session
          if (session === undefined) throw new Error(t('file.sessionUnavailable'))
          const result = await session.command('/compact')
          if (!result.ok) throw new Error(result.error.message)
          return result.value.matched
        },
        retry: (failureSeq) => { inputHub.retry(sessionId, failureSeq) },
        hooks: {
          stopShortcut,
          newlinePreferences: ctx.configForms.embeddedPreferences,
          busyEnter: submissionPolicy.busyEnter,
          fileUploads: conversation.fileUploads,
          notices: shell.notices,
          lexicon: shell.lexicon,
          menuLauncher: inputTriggers?.launcher ?? ABSENT_MENU_LAUNCHER,
        },
      }
    },
  }, InputBar)

  const targetSession = (sessionId?: SessionId): SessionId => {
    const target = sessionId ?? (ctx.uiSession.adapter.current.getSnapshot().key as SessionId | undefined)
    if (target === undefined) throw new Error('Session is not ready')
    return target
  }
  interface MarketPrewarm {
    readonly type: 'wangh:dsh:market-prewarm'
    readonly sessionId: string
  }
  interface MarketUse {
    readonly type: 'wangh:dsh:market-use'
    readonly sessionId: string
    readonly skillId: string
    readonly requestId: string
    readonly prompt?: string
    readonly enableSubagents?: boolean
  }
  type MarketMessage = MarketPrewarm | MarketUse
  /** Parse one Host market message; anything else is not addressed to the bridge. */
  const marketMessage = (value: unknown): MarketMessage | undefined => {
    if (typeof value !== 'object' || value === null) return undefined
    const data = value as Record<string, unknown>
    const { type, sessionId, skillId, requestId, prompt } = data
    if (typeof sessionId !== 'string') return undefined
    if (type === 'wangh:dsh:market-prewarm') return { type, sessionId }
    if (type !== 'wangh:dsh:market-use' || typeof skillId !== 'string' || typeof requestId !== 'string'
      || (prompt !== undefined && typeof prompt !== 'string')) return undefined
    return { type, sessionId, skillId, requestId, enableSubagents: data.enableSubagents === true, ...prompt === undefined ? {} : { prompt } }
  }
  const insertCommand = (sessionId: SessionId, name: string, prompt = ''): boolean => {
    const shell = inputHub.shell(sessionId)
    const { phase, draftRev } = shell.snapshot
    if (phase === 'adjudicating' || phase === 'submitting') return false
    return shell.insertText(prompt === '' ? `/${name} ` : `/${name} ${prompt}\n\n`, { start: 0, end: 0, draftRev })
  }
  slots.inject('conversation.input.left', () => slots.register({
    name: 'conversation.input.left', id: 'extensions', order: -10, locale: NS,
    inject: (sessionId: SessionId): ExtensionControlInjected => {
      const teamRemote = dshEmbedded() ? ctx.get('remote.agentTeams') : undefined
      return {
      openMarket: (skillId) => window.parent.postMessage({ type: 'wangh:dsh:market-open', skillId, sessionId: targetSession(sessionId) }, window.location.origin),
      insertGoal: () => insertCommand(targetSession(sessionId), 'goal'),
      listTools: async (signal: AbortSignal) => {
        signal.throwIfAborted()
        const result = await ctx.remote.session.toolCatalog({ sessionId: targetSession(sessionId) })
        if (!result.ok) throw new Error(result.error.message)
        return result.value.tools
      },
      selectTools: async (selected, subagentsEnabled, webToolOverrides) => {
        const result = await ctx.remote.session.selectTools({ sessionId: targetSession(sessionId), tools: [...selected],
          ...(subagentsEnabled === undefined ? {} : { subagentsEnabled }),
          ...(webToolOverrides === undefined ? {} : { webToolOverrides }) })
        if (!result.ok) throw new Error(result.error.message)
        return result.value.tools
      },
      ...(teamRemote !== undefined ? {
        selectTeamMode: async (enabled: boolean) => {
          const result = await teamRemote.setEnabled(targetSession(sessionId), enabled)
          if (!result.ok) throw new Error(result.error.message)
        },
      } : {}),
      }
    },
  }, ExtensionControl))
  if (dshEmbedded()) {
    // Host context (a Library passage or region capture) lands in the draft as soon as the
    // Session is current; it never waits for optional services such as the skill market.
    // The Host resends an unanswered request, so each request id is applied once.
    const answered = new Map<string, boolean>()
    ctx.effect(() => {
      const receive = (event: MessageEvent): void => {
        if (event.origin !== window.location.origin || event.source !== window.parent) return
        const insertion = hostDraftInsertion(event.data)
        if (insertion === undefined) return
        let ok = answered.get(insertion.requestId)
        if (ok === undefined) {
          ok = insertHostDraft(insertion)
          if (ok) answered.set(insertion.requestId, true)
          if (answered.size > 32) answered.delete(answered.keys().next().value as string)
        }
        window.parent.postMessage({ type: 'wangh:dsh:insert-draft-result', sessionId: insertion.sessionId,
          requestId: insertion.requestId, ok }, window.location.origin)
      }
      window.addEventListener('message', receive)
      return () => { window.removeEventListener('message', receive) }
    }, 'ui-conversation: host draft bridge')
  }
  /** Apply one Host draft insertion to the current Session's idle composer. @returns whether it landed. */
  function insertHostDraft(insertion: HostDraftInsertion): boolean {
    const target = ctx.uiSession.adapter.current.getSnapshot().key as SessionId | undefined
    if (target === undefined || insertion.sessionId !== target) return false
    const shell = inputHub.shell(target)
    if (shell.snapshot.phase === 'adjudicating' || shell.snapshot.phase === 'submitting') return false
    if (insertion.file !== undefined) return addComposerFiles(target, [insertion.file]) === null
    if (insertion.passage !== undefined) {
      const references = [hostPassageReference(insertion.passage)]
      return insertion.image === undefined ? shell.addFiles(references, [])
        : addComposerFiles(target, [hostImageFile(insertion.image)], undefined, references) === null
    }
    if (insertion.image !== undefined && addComposerFiles(target, [hostImageFile(insertion.image)]) !== null) return false
    if (insertion.text.trim() === '') return true
    const { draft, draftRev } = shell.snapshot
    return shell.insertText(appendedDraftContext(draft, insertion.text), { start: draft.length, end: draft.length, draftRev })
  }
  if ((globalThis as { __DSH_EMBEDDED__?: boolean }).__DSH_EMBEDDED__ === true) {
    // Market choices preserve the Session mode; professional search only enables its tool.
    ctx.inject(['remote', 'remote.skills'], (market) => market.effect(() => {
      const lifetime = new AbortController()
      const receive = (event: MessageEvent): void => {
        if (event.origin !== window.location.origin || event.source !== window.parent) return
        const target = ctx.uiSession.adapter.current.getSnapshot().key as SessionId | undefined
        const message = marketMessage(event.data)
        if (message === undefined || target === undefined) return
        if (message.type === 'wangh:dsh:market-prewarm') {
          // Opening the market reads the catalog once so the Host's skill
          // registry is warm before the user picks a skill.
          if (message.sessionId === target) void market.remote.skills.list({ sessionId: target }, lifetime.signal)
          return
        }
        const data = message
        if (data.sessionId !== target) {
          // The Host addressed a Session this document has left. Answer at once
          // so the market can retry instead of waiting for its timeout.
          window.parent.postMessage({ type: 'wangh:dsh:market-use-result', sessionId: data.sessionId,
            requestId: data.requestId, ok: false, error: t('capabilities.skill.notReady') }, window.location.origin)
          return
        }
        const current = (): boolean => !lifetime.signal.aborted && ctx.uiSession.adapter.current.getSnapshot().key === target
        const reply = (ok: boolean, error?: string, openExtensions = false): void => {
          if (current()) window.parent.postMessage({ type: 'wangh:dsh:market-use-result', sessionId: target,
            requestId: data.requestId, ok, error, openExtensions }, window.location.origin)
        }
        const enableMarketTools = async (includeSubagents = false): Promise<boolean> => {
          const catalog = await ctx.remote.session.toolCatalog({ sessionId: target })
          if (!catalog.ok) throw new Error(catalog.error.message)
          if (!current()) return false
          const requested = catalog.value.tools.filter(tool => tool.name === 'web_research' || (includeSubagents && tool.group === 'subagents'))
          if (requested.every(tool => tool.enabled)) return requested.length > 0
          const tools = catalog.value.tools.filter(tool => tool.enabled || requested.includes(tool))
          const selected = await ctx.remote.session.selectTools({ sessionId: target,
            tools: tools.map(tool => tool.name),
            subagentsEnabled: tools.some(tool => tool.group === 'subagents' || tool.group === 'workflow'),
          })
          if (!selected.ok) throw new Error(selected.error.message)
          return requested.every(tool => selected.value.tools.includes(tool.name))
        }
        void (async () => {
          if (data.skillId === 'professional-search') {
            if (!await enableMarketTools()) throw new Error(t('capabilities.unavailable'))
            reply(true, undefined, true)
            return
          }
          const result = await market.remote.skills.list({ sessionId: target }, lifetime.signal)
          if (!result.ok) throw new Error(result.error.message)
          const skill = result.value.skills.find(item => item.name === data.skillId)
          if (skill === undefined) throw new Error(t('capabilities.empty'))
          if (!current()) return
          if (skill.enabled === false) {
            const selection = await ctx.remote.session.selectSkills({ sessionId: target,
              skills: result.value.skills.filter(item => item.enabled !== false || item.name === data.skillId).map(item => item.name) })
            if (!selection.ok) throw new Error(selection.error.message)
          }
          if (!current()) return
          const showExtensions = data.skillId === 'investment-assistant' && await enableMarketTools(data.enableSubagents)
          if (!current()) return
          if (!insertCommand(target, data.skillId, data.prompt)) throw new Error(t('capabilities.skill.notReady'))
          reply(true, undefined, showExtensions)
        })().catch((error: unknown) => { reply(false, error instanceof Error ? error.message : String(error)) })
      }
      window.addEventListener('message', receive)
      return () => { lifetime.abort(); window.removeEventListener('message', receive) }
    }, 'ui-conversation: market draft bridge'))
  }

  slots.inject('main', function* () {
    yield slots.register({
      name: 'main',
      key: 'conversation',
      children: { 'main.conversation': { kind: 'single', scope: 'session-maybe', inject: shellInjected } },
    }, ConversationPanel)
    yield registerConversationRoot()
    yield registerConversationContent()
    yield registerConversationSession()
    yield registerHeader()
    yield registerSessionHeader()
    yield registerComposerBar()
  })

  ctx.plugin(ConversationController, {
    input: inputHub,
    blocks: composerBlocks,
    maxConcurrentFileUploads: fileUploadLimit,
  })
  ctx.plugin(todoDockEntry)
  ctx.plugin(queueDockEntry)
}
