/**
 * Unified Web `@` reference source. File and session discovery run through
 * the cancellable generated Remote namespaces in parallel with deterministic
 * ordering and labels.
 * Candidate requests retain an existing Client Session through completion
 * and wait for its initial history open to succeed before contacting the Host.
 *
 * File rows sit under a Files tab and session rows under a Conversations tab;
 * the menu shows the tabs only when both kinds are present. A file row and its
 * chip read the candidate's Host `label` when one is given, while the mention
 * keeps the candidate path.
 *
 * Rows carry only what distinguishes them: a file names its parent directory
 * (nothing at the workspace root), a directory listing names none because its
 * breadcrumb already does, and a session names its workspace only when that
 * workspace is not the current one. A session is dated from the Host session
 * list, so the `@` menu and the session list never disagree about its age.
 *
 * A file or folder mention in sent text renders as a chip only after the
 * Session's filesystem confirms the path exists; picking a listed candidate
 * confirms it, and any other mention stays original text until a Host stat
 * answers.
 *
 * @module @deepseek-ai/dsh-client-ui-reference/client
 */
// Type-only: pulls the generated Remote API and ctx.remote merge through the Client assembly boundary.
import type {} from '@deepseek-ai/dsh-api-remotes/client'
// Type-only: pulls the locale plugin's Context merge (ctx.locale).
import type {} from '@deepseek-ai/dsh-client-locale/client'
import type {} from '@deepseek-ai/dsh-client-ui-sidebar-right/client'
import type {} from '@deepseek-ai/dsh-client-ui-renderer/client'
import type { Context as ClientContext } from '@deepseek-ai/cordis'
import type { ISessions } from '@deepseek-ai/dsh-api-session-controller/client'
import { sessionDirectory } from '@deepseek-ai/dsh-api-session-controller/client/directories'
import { relativeTime } from '@deepseek-ai/dsh-client-ui-primitives/client'
import type { UserTextNodeProps } from '@deepseek-ai/dsh-client-ui-conversation/client'
import {
  FileReference, FolderReference, type FileReferenceInjected, type PathPresenceInjected,
} from './FileReference.tsx'
import { createPathPresence, type MentionSessionId } from './path-presence.ts'
import { fileReferenceRule, folderReferenceRule, mentionPath } from './user-text-rules.ts'
export type {} from './user-text-rules.ts'
import type {
  ClientSessionContext, InputTriggerCrumb, InputTriggerServiceContract, InputTriggerSource,
} from '@deepseek-ai/dsh-client-ui-input-trigger/client'
import { formatFileMention } from '@deepseek-ai/dsh-file-reference/grammar'
import type { FileReferenceCandidate } from '@deepseek-ai/dsh-file-reference/types'
import type { SessionReferenceMentionCandidate } from '@deepseek-ai/dsh-session-reference/types'
import { abbreviateHomePath, fileAddressFor, resolveWorkspacePath } from '@deepseek-ai/dsh-util-workspace-path'
import { en, ja, es, fr, de, ru, pt, NS, zh, type ReferenceKey } from './locales.ts'
import { registerReferenceMenu } from './context-menu.ts'
import { registerSessionDrop } from './session-drop.ts'

declare module '@deepseek-ai/dsh-api-session-controller/client' {
  interface SessionReferenceSourceMap {
    /** File and Session candidates waiting for initial history and their RPC results. */
    referenceCandidates: unknown
  }
}

/** Required services: the trigger registry, the Remote namespaces, and the copy. */
export const inject = [
  'inputTriggers', 'locale', 'sessions', 'remote', 'remote.fileReferences',
  'remote.sessionReferenceResolver', 'remote.workspaceFiles', 'sidebarRight', 'slots', 'uiConversation',
]

/**
 * Register the combined `@file` / `@session` source and independent file/folder text providers.
 * @param ctx - client root context.
 */
export function apply(ctx: ClientContext): void {
  ctx.effect(() => ctx.locale.register(NS, { zh, en, ja, es, fr, de, ru, pt }), 'ui-reference: dictionaries')
  const t = ctx.locale.bind(NS)
  ctx.inject(['contextMenus', 'conversation'], (menuCtx) => { registerReferenceMenu(menuCtx, t) })
  ctx.inject(['conversation'], (dropCtx) => { registerSessionDrop(dropCtx, t) })
  const sessions = ctx.get('sessions') as ISessions
  const aliases: DirectoryAliases = new Map()
  const presence = createPathPresence((sessionId, path, signal) => ctx.remote.workspaceFiles.stat(sessionId, path, signal))
  ctx.effect(() => () => { presence.dispose() }, 'ui-reference: mention path stats')
  const presenceFor = (sessionId: MentionSessionId): PathPresenceInjected => ({
    keyedHooks: { pathPresence: path => presence.source(sessionId, path) },
  })
  ctx.uiConversation.userText.register(fileReferenceRule)
  ctx.uiConversation.userText.register(folderReferenceRule)
  ctx.slots.inject('conversation.user.text.node', function* () {
    yield ctx.slots.register({
      name: 'conversation.user.text.node', key: 'file', priority: 100, locale: NS,
      inject: (sessionId: UserTextNodeProps<'file'>['sessionId']): FileReferenceInjected => ({
        ...presenceFor(sessionId),
        resolveFilePath: path => resolveWorkspacePath(sessionDirectory(sessions, sessionId), path),
        openFile: (path) => {
          ctx.sidebarRight.openResource(fileAddressFor(sessionId, sessionDirectory(sessions, sessionId), path))
        },
      }),
    }, FileReference)
    yield ctx.slots.register({
      name: 'conversation.user.text.node', key: 'folder', priority: 100, inject: presenceFor,
    }, FolderReference)
  })
  const source: InputTriggerSource = {
    trigger: '@',
    name: 'reference',
    showGroupTitle: false,
    async candidates(session: ClientSessionContext, { query, quoted, drilled, signal }) {
      if (sessions.binding(session.sessionId) === undefined) {
        throw new Error(`reference candidates require a retained session "${session.sessionId}"`)
      }
      const [fileItems, sessionItems] = await sessions.using(
        session.sessionId,
        { source: 'referenceCandidates', signal },
        async (reference) => {
          signal.throwIfAborted()
          const state = reference.binding.session.getSnapshot()
          if (state.openState !== 'open') {
            throw state.openError ?? new Error(`session "${session.sessionId}" is not open`)
          }
          const fileLookup = ctx.remote.fileReferences.list(session.sessionId, query, signal)
            .then(result => result.ok ? result.value : [])
          const sessionLookup = quoted === true
            ? Promise.resolve([] as SessionReferenceMentionCandidate[])
            : ctx.remote.sessionReferenceResolver.candidates(session.sessionId, query, signal)
              .then(result => result.ok ? result.value : [])
          return Promise.all([fileLookup, sessionLookup])
        },
      )
      if (signal.aborted) return []
      for (const candidate of fileItems) rememberAlias(aliases, candidate)
      // The header already names the directory being listed; rows repeat it only
      // when there is no header to carry it.
      const withLocation = crumbsFor(query, quoted === true, drilled, t, aliases) === undefined
      const now = Date.now()
      const home = ctx.remote.$host.home
      const listed = sessions.list.getSnapshot().byId
      const sessionRows = sessionItems.map((candidate) => {
        const summary = listed[candidate.sessionId]
        const child = summary?.origin === 'subagent' && summary.parentId === session.sessionId
        return {
          child,
          row: sessionCandidate(
            candidate,
            candidate.displayTitle ?? candidate.label,
            summary?.updatedAt ?? candidate.createdAt,
            now,
            home,
            t(child ? 'section.subagents' : 'section.sessions'),
            t,
          ),
        }
      })
      return [
        ...fileItems.flatMap(candidate => fileCandidate(candidate, quoted === true, withLocation, t)),
        ...sessionRows.filter(item => item.child).map(item => item.row),
        ...sessionRows.filter(item => !item.child).map(item => item.row),
      ]
    },
    header(_session: ClientSessionContext, req) {
      return crumbsFor(req.query, req.quoted === true, req.drilled, t, aliases)
    },
    onPick({ candidate, session, action }) {
      const value = parseCandidate(candidate.value)
      if (value?.kind === 'file') {
        // A directory row carries two verbs: the settling pick resolves the
        // folder itself as an atomic reference, while the drill action (Tab /
        // row chevron / a header crumb) keeps the literal descent text and
        // the open menu.
        if (value.fileKind === 'directory' && action === 'drill') {
          const quoted = value.mention.startsWith('@"')
          return { browse: { query: value.mention.slice(quoted ? 2 : 1), quoted } }
        }
        // Directory completion keeps quoted paths open for browsing; a settled
        // reference uses the same complete token as a file or Files insertion.
        const listed = value.fileKind === 'directory' && value.mention.startsWith('@"')
          ? `${value.mention}"` : value.mention
        const mention = absoluteMention(listed, sessionDirectory(sessions, session.sessionId))
        presence.confirm(session.sessionId, mentionPath(mention))
        return {
          insert: {
            source: 'reference',
            ref: mention,
            label: value.fileKind === 'directory' ? `${value.label}/` : value.label,
            appearance: value.fileKind === 'directory' ? 'folder' : 'file',
            clipboardText: mention,
          },
        }
      }
      if (value?.kind === 'session') {
        return {
          insert: {
            source: 'reference',
            ref: value.mention,
            label: value.label,
            appearance: 'session',
            clipboardText: value.mention,
          },
        }
      }
      return undefined
    },
    openReference(session, { ref, appearance }) {
      if (appearance !== 'file') return false
      const path = mentionPath(ref)
      ctx.sidebarRight.openResource(fileAddressFor(session.sessionId, sessionDirectory(sessions, session.sessionId), path))
      return true
    },
    codec: {
      clipboardText: ref => ref,
      serialize: ref => Promise.resolve(ref),
    },
  }
  const inputTriggers = ctx.get('inputTriggers') as InputTriggerServiceContract
  ctx.effect(() => inputTriggers.registerSource(source), 'ui-reference: @ source')
}

type Translate = (key: ReferenceKey, params?: Record<string, unknown>) => string

/** Host directory prefixes mapped to the label prefix the Host shows for them. */
type DirectoryAliases = Map<string, string>

const MAX_ALIASES = 64

/**
 * Learn which leading path segments a Host label replaces, from one labelled
 * candidate whose trailing segments match its label.
 * @param aliases - bounded map from Host directory prefix to label prefix.
 * @param candidate - one file candidate.
 */
function rememberAlias(aliases: DirectoryAliases, candidate: FileReferenceCandidate): void {
  if (candidate.label === undefined) return
  const path = candidate.path.split('/')
  const label = candidate.label.split('/')
  let shared = 0
  while (shared < label.length && shared < path.length - 1
    && path[path.length - 1 - shared] === label[label.length - 1 - shared]) shared += 1
  if (shared === 0) return
  const prefix = path.slice(0, path.length - shared).join('/')
  if (prefix === '') return
  aliases.delete(prefix)
  aliases.set(prefix, label.slice(0, label.length - shared).join('/'))
  if (aliases.size > MAX_ALIASES) aliases.delete(aliases.keys().next().value as string)
}
/**
 * Spell a listed mention by its absolute path, so the sent text names the same file after the Session's directory moves.
 * @param mention - the listed `@path` spelling, relative to the Session's directory.
 * @param directory - the Session's directory, when known.
 * @returns the absolute spelling; the listed one when the path is already absolute, no directory is known, or the
 *   absolute path cannot be written as a mention.
 */
function absoluteMention(mention: string, directory: string | undefined): string {
  const listed = mentionPath(mention)
  const path = resolveWorkspacePath(directory, listed)
  if (path === listed) return mention
  return formatFileMention({ path, kind: 'file' }, mention.startsWith('@"')) ?? mention
}

type ReferenceCandidateValue =
  | { kind: 'file'; fileKind: FileReferenceCandidate['kind']; label: string; mention: string }
  | { kind: 'session'; label: string; mention: string }

/**
 * The breadcrumb of a drilled directory listing, from the workspace root down
 * to the directory being listed.
 *
 * Only a drill produces one: a path the user typed carries its own context in
 * the draft, while a drill replaced the text they were reading with a deeper
 * one and owes them the way back.
 * @param query - the live query, path text following `@` or `@"`.
 * @param quoted - whether the active token is an open quoted path.
 * @param drilled - whether a drill pick, rather than typing, produced the query.
 * @param t - the reference dictionary.
 * @returns the crumbs, or undefined when this listing needs no header.
 */
function crumbsFor(
  query: string,
  quoted: boolean,
  drilled: boolean,
  t: Translate,
  aliases: DirectoryAliases = new Map(),
): readonly InputTriggerCrumb[] | undefined {
  if (!drilled) return undefined
  const slash = query.lastIndexOf('/')
  if (slash < 0) return undefined
  const directory = query.slice(0, slash)
  const crumbs: InputTriggerCrumb[] = [{
    label: t('crumb.root'),
    value: directoryValue(t('crumb.root'), quoted ? '@"' : '@'),
  }]
  // A Host address the Host labels starts from its label, not its internal path.
  const base = [...aliases.keys()]
    .filter(prefix => directory === prefix || directory.startsWith(`${prefix}/`))
    .sort((a, b) => b.length - a.length)[0]
  const segments = directory.slice(base?.length ?? 0).split('/').filter(segment => segment !== '')
  if (base !== undefined) {
    const label = aliases.get(base) ?? ''
    const mention = formatFileMention({ path: base, kind: 'directory' }, quoted)
    if (mention === undefined) return undefined
    if (label !== '') {
      crumbs.push({ label, value: directoryValue(label, mention), ...(segments.length === 0 ? { current: true } : {}) })
    } else {
      crumbs[0] = { ...crumbs[0]!, value: directoryValue(t('crumb.root'), mention), ...(segments.length === 0 ? { current: true } : {}) }
    }
  }
  for (const [index, segment] of segments.entries()) {
    const path = [...(base === undefined ? [] : [base]), ...segments.slice(0, index + 1)].join('/')
    const mention = formatFileMention({ path, kind: 'directory' }, quoted)
    // A trail whose steps cannot all be written back as mention text would
    // send the user somewhere they did not click; show no header instead.
    if (mention === undefined) return undefined
    crumbs.push({
      label: segment,
      value: directoryValue(segment, mention),
      ...(index === segments.length - 1 ? { current: true } : {}),
    })
  }
  return crumbs
}

/** Project one directory destination as the drill payload `onPick` already understands. */
function directoryValue(label: string, mention: string): string {
  const value: ReferenceCandidateValue = { kind: 'file', fileKind: 'directory', label, mention }
  return JSON.stringify(value)
}

function fileCandidate(
  candidate: FileReferenceCandidate,
  preserveQuote: boolean,
  withLocation: boolean,
  t: Translate,
) {
  const mention = formatFileMention(candidate, preserveQuote)
  if (mention === undefined) return []
  // The row and the inserted chip read the Host label; the mention keeps the path.
  const shown = candidate.label ?? candidate.path
  const slash = shown.lastIndexOf('/')
  const name = shown.slice(slash + 1)
  const parent = slash < 0 ? '' : shown.slice(0, slash)
  const directory = candidate.kind === 'directory'
  const value: ReferenceCandidateValue = {
    kind: 'file',
    fileKind: candidate.kind,
    label: name,
    mention,
  }
  return [{
    name: `${name}${directory ? '/' : ''}`,
    // The location is the parent alone: repeating the name the row already
    // shows says nothing, and a workspace-root entry has no parent to name.
    ...(withLocation && parent !== '' ? { description: parent } : {}),
    icon: directory ? 'folder' as const : 'file' as const,
    section: t('section.files'),
    tab: t('tab.files'),
    value: JSON.stringify(value),
    ...(directory ? { drill: true } : {}),
  }]
}

function sessionCandidate(
  candidate: SessionReferenceMentionCandidate,
  label: string,
  updatedAt: number,
  now: number,
  home: string | undefined,
  section: string,
  t: Translate,
) {
  const { unit, n } = relativeTime(updatedAt, now)
  const age = unit === 'now' ? t('time.now') : t(`time.${unit}`, { n })
  // Candidates are ranked by workspace affinity, so the location only tells
  // the user something when it is not the workspace they are already in.
  const location = candidate.sameWorkspace
    ? undefined
    : candidate.cwd === undefined ? t('candidate.noCwd') : abbreviateHomePath(candidate.cwd, home)
  const value: ReferenceCandidateValue = {
    kind: 'session',
    label,
    mention: candidate.mention,
  }
  return {
    name: label,
    description: location === undefined ? age : `${location} · ${age}`,
    icon: 'session' as const,
    section,
    tab: t('tab.sessions'),
    value: JSON.stringify(value),
  }
}

function parseCandidate(value: string | undefined): ReferenceCandidateValue | undefined {
  if (value === undefined) return undefined
  return JSON.parse(value) as ReferenceCandidateValue
}
