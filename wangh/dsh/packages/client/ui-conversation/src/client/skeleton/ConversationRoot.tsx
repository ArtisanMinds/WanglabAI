// Resident conversation skeleton. Hero chrome, composer positioning, the
// chain, AND the composer bar (session-maybe slot) stay mounted across
// no-session/session transitions — the bar renders inert via owner props.

import { useCallback, useEffect, useRef, useState } from 'react'
import clsx from 'clsx'
import { dshEmbedded, dshReadOnly, type WorkspaceId } from '@deepseek-ai/dsh-client-runtime/client'
import type { ConversationSlotProps, InputZone } from '../contract/slots.ts'
import { HeroGlow, HeroShell, WorkspaceChip, workspaceLabel } from './EmptyHero.tsx'
import css from './ConversationRoot.module.css'

interface WanghWorkspaceWindow extends Window {
  __DSH_SESSION_ID__?: unknown
  __WANGH_WORKSPACE__?: unknown
}

function hostSessionId(
  value: unknown = typeof window === 'undefined'
    ? undefined
    : (window as WanghWorkspaceWindow).__DSH_SESSION_ID__,
): string | undefined {
  return typeof value === 'string' && value !== '' ? value : undefined
}

function hostWorkspaceLabel(
  value: unknown = typeof window === 'undefined'
    ? undefined
    : (window as WanghWorkspaceWindow).__WANGH_WORKSPACE__,
): string | undefined {
  if (typeof value !== 'object' || value === null) return undefined
  const label = (value as { label?: unknown }).label
  return typeof label === 'string' && label.trim() !== '' ? label.trim() : undefined
}

function hostWorkspaceIsDraft(
  value: unknown = typeof window === 'undefined'
    ? undefined
    : (window as WanghWorkspaceWindow).__WANGH_WORKSPACE__,
): boolean {
  if (typeof value !== 'object' || value === null) return false
  return (value as { chatPath?: unknown }).chatPath === '/'
}

/** Full props composed from the slot contract. */
export type ConversationRootProps = ConversationSlotProps

export function ConversationRoot({
  sessionId, useSession, useSessions, useWorkspaces, useInput, useComposerBlock,
  renderSlot, renderSlotChain, selectWorkspace, t,
}: ConversationRootProps) {
  const openState = useSession(s => s.openState)
  const composerPhase = useSession(s => s.composerPhase)
  const pending = useSession(s => s.pending) ?? []
  const session = useSession(s => s)
  const inputState = useInput(s => s)
  const cwd = useSessions(s => sessionId === undefined ? undefined : s.byId[sessionId]?.cwd)
  const summaryBlank = useSessions(s => sessionId === undefined ? undefined : s.byId[sessionId]?.blank)
  const workspaces = useWorkspaces(s => s)
  // A plugin this package cannot import (ui-model-selection) says this session cannot
  // send; its reason is already localized by whoever raised it.
  const composerBlock = useComposerBlock(block => block)
  const embedded = dshEmbedded()
  const readOnly = dshReadOnly()

  const [pickerOpen, setPickerOpen] = useState(false)
  const [hostWorkspace, setHostWorkspace] = useState(hostWorkspaceLabel)
  const [hostSession, setHostSession] = useState(hostSessionId)
  const [hostDraft, setHostDraft] = useState(hostWorkspaceIsDraft)
  const [pendingWorkspaceId, setPendingWorkspaceId] = useState<WorkspaceId | undefined>()
  const [sessionViews, setSessionViews] = useState<Record<string, string>>({})
  const pickerAnchor = useRef<HTMLButtonElement>(null)
  const activeView = sessionId === undefined
    ? 'chat'
    : sessionViews[sessionId] ?? 'chat'
  const onViewChange = useCallback((view: string): void => {
    if (sessionId === undefined) return
    setSessionViews(current => current[sessionId] === view
      ? current
      : { ...current, [sessionId]: view })
  }, [sessionId])

  useEffect(() => {
    const update = (event: Event): void => {
      const binding = (event as CustomEvent<unknown>).detail
      setHostWorkspace(hostWorkspaceLabel(binding))
      setHostDraft(hostWorkspaceIsDraft(binding))
      setHostSession(hostSessionId(
        typeof binding === 'object' && binding !== null
          ? (binding as { sessionId?: unknown }).sessionId
          : undefined,
      ))
    }
    window.addEventListener('wangh:workspace-bound', update)
    return () => { window.removeEventListener('wangh:workspace-bound', update) }
  }, [])

  // Publishes the seat's live height as --dsh-composer-height on the scroll
  // body so floating controls (ChatView back-to-bottom) clear the composer as
  // it grows. Callback ref, not an effect; stable identity prevents observer
  // churn while the first blank session fills the resident body outlet.
  const seatObserver = useRef<ResizeObserver | null>(null)
  const seatResizeRef = useCallback((seat: HTMLDivElement | null): void => {
    seatObserver.current?.disconnect()
    seatObserver.current = null
    const scroller = seat?.parentElement ?? null
    if (seat === null || scroller === null) return
    seatObserver.current = new ResizeObserver(() => {
      scroller.style.setProperty('--dsh-composer-height', `${seat.offsetHeight}px`)
    })
    seatObserver.current.observe(seat)
  }, [])

  const sessionWorkspace = sessionId === undefined
    ? undefined
    : workspaces.items.find(workspace => workspace.sessionIds.includes(sessionId))
  const pendingWorkspace = workspaces.items.find(
    workspace => workspace.workspaceId === pendingWorkspaceId,
  )

  // Clear the pending pick once the session lands in it, or when the picked
  // workspace disappears from a ready list (deleted from the sidebar).
  useEffect(() => {
    if (pendingWorkspaceId === undefined) return
    if (sessionWorkspace?.workspaceId === pendingWorkspaceId
      || (workspaces.phase === 'ready' && pendingWorkspace === undefined)) {
      setPendingWorkspaceId(undefined)
    }
  }, [pendingWorkspaceId, sessionWorkspace?.workspaceId, workspaces.phase, pendingWorkspace])

  // While a session is still replaying (loading + blank) the hero/docked
  // choice is unknowable — render the composer hidden instead of flashing
  // the centered hero and snapping to the docked bar (or vice versa).
  // Exemption: a session the list summary already proves blank can only
  // land on the hero, so hiding would blank the column for the whole
  // history round-trip (the startup auto-selection flash) for nothing.
  // The exemption is deliberately open-state-wide, not loading-only: a
  // summary-blank session is the hero before its open starts (`cold`) and
  // after one fails (`error`) for the same reason — there is no history.
  const hostSessionSettling = embedded && hostSession !== undefined && sessionId !== hostSession
  const settling = activeView === 'chat'
      && sessionId !== undefined
      && composerPhase === 'blank'
      && openState === 'loading'
      && !hostDraft
      && summaryBlank !== true
  const hero = sessionId === undefined
    || (activeView === 'chat'
      && ((embedded && hostDraft)
        || (composerPhase === 'blank' && (openState === 'open' || summaryBlank === true))))
  const zone: InputZone | undefined =
    session === undefined || inputState === undefined ? undefined : { session, input: inputState }

  const chipTitle = embedded
    ? hostWorkspace ?? t('workspace.conversationScope')
    : pendingWorkspace?.title
      ?? (sessionId === undefined
        ? t('hero.defaultWorkspace')
        : sessionWorkspace?.title
          ?? (workspaces.phase === 'ready' || cwd === undefined || cwd === ''
            ? undefined
            : workspaceLabel(cwd)))
      ?? t('hero.defaultWorkspace')

  const heroWorkspaceRow = (
    <div className={css.heroWorkspaceRow}>
      <WorkspaceChip
        buttonRef={pickerAnchor}
        label={chipTitle}
        menuOpen={pickerOpen}
        onClick={() => { setPickerOpen(open => !open) }}
        t={t}
      />
      {renderSlot('conversation.hero.workspace', {
        open: pickerOpen,
        anchorRef: pickerAnchor,
        selectedId: embedded ? undefined : pendingWorkspaceId ?? sessionWorkspace?.workspaceId,
        onPick: (workspaceId) => {
          setPickerOpen(false)
          setPendingWorkspaceId(workspaceId)
          void selectWorkspace(workspaceId).catch(() => {
            setPendingWorkspaceId(current => current === workspaceId ? undefined : current)
          })
        },
        onClose: () => { setPickerOpen(false) },
      })}
      {renderSlot('conversation.hero.agentPreset', {})}
    </div>
  )

  // The default-workspace chip and the Workspace-trigger input travel together:
  // the picker remains available, but a cold start never requires a directory
  // choice. A blank session whose workspace vanished can still be retargeted.
  // bar is ONE session-maybe slot rendered unconditionally — inert is a prop,
  // not a different tree, so the textarea DOM survives the transition.
  // The server creates/binds a default workspace before exposing a scoped
  // session.  Only an unscoped surface is inert; a missing workspace-list
  // response must not disable the composer or force a directory choice.
  const inert = sessionId === undefined || hostSessionSettling
  // A raised block is the same inert posture with the blocker's own reason:
  // one disabled textarea, never a second tree. Runtime readiness, rather than
  // a workspace picker, is the only prerequisite for the first prompt.
  const blocked = !inert && composerBlock !== undefined
  const inputBar = renderSlot('conversation.composer.bar', {
    variant: hero ? 'hero' : 'composer',
    workspacePickerOpen: pickerOpen,
    ...(hostSessionSettling
      ? { disabled: true, placeholder: t('placeholder.workspace') }
      : inert
        ? {
          disabled: true,
          placeholder: t('placeholder.workspace'),
          onRequestWorkspace: () => { setPickerOpen(true) },
        }
        : blocked
        // `blocked`, not `disabled`: the bar refuses input either way, but a
        // block keeps the model seat live because choosing a model is how the
        // user clears it.
          ? { blocked: composerBlock, placeholder: composerBlock.reason }
          : hero ? { placeholder: t('placeholder.hero') } : {}),
    overlay: renderSlot('conversation.input.overlay', {}),
    // The Extensions control is a session-maybe seat.  Keep it mounted on the
    // blank Hero so an embedded draft can configure Chat/Work capabilities
    // before OpenWebUI materializes a durable chat row; its injected face uses
    // the host's ephemeral DSH session id during that phase.
    leftItems: renderSlot('conversation.input.left', zone ?? {}),
    rightItems: zone === undefined ? null : renderSlot('conversation.input.right', zone),
    // Stats band under the card, inside the bar's width column so both
    // share one constraint (composer.dock = stats-line family).
    footer: !hero && zone !== undefined ? renderSlot('conversation.composer.dock', zone) : null,
  })

  const composerBar = (
    <div className={clsx(css.composerStack, hero && css.composerHero)}>
      {hero && <HeroGlow className={css.heroGlow} />}
      {hero && <HeroShell t={t} renderSlot={renderSlot} />}
      {hero && heroWorkspaceRow}
      {zone !== undefined && renderSlot('conversation.input.dock', zone)}
      {inputBar}
    </div>
  )

  const phase = settling ? 'settling' : hero ? 'hero' : 'active'
  const composer = renderSlotChain(
    'conversation.composer',
    { interactions: pending, session },
    { fallback: composerBar, overlay: true },
  )

  // Sticky wraps the whole chain output (fallback + elected overlay), not
  // only `.composerStack`: overlay:true renders those as siblings, and sticky
  // on the fallback alone would leave Question/Approval panels at the content
  // end off-screen when the user is not pinned to the floor.
  const composerSeat = (
    <div ref={seatResizeRef} className={css.composerSeat} data-composer-seat="">
      {composer}
    </div>
  )
  const sessionViewOwner = { onViewChange, hostDraft: embedded && hostDraft }

  return (
    <div className={css.root} data-phase={readOnly ? 'active' : phase} data-conversation-drop-target={readOnly ? undefined : ''}>
      {renderSlot('conversation.session.header', sessionViewOwner)}
      <div className={css.scrollBody} data-conversation-scroll="">
        {renderSlot('conversation.session', sessionViewOwner)}
        {readOnly
          ? zone !== undefined && <div className={css.inspectionStats}>
            {renderSlot('conversation.composer.dock', zone)}
          </div>
          : composerSeat}
      </div>
    </div>
  )
}
