/**
 * Three-column, two-row shell frame, registered into the built-in 'root' slot (the web
 * shell renders only 'root'). Owns the grid tracks (sidebar | center |
 * details), the drag handles (pointer capture + rAF throttle), the concession
 * chain (columns.ts), and the child-slot render decisions: the sidebar slot
 * renders HERE with live parameters from the concession solve, and the
 * session-aware occupants render in fixed column positions; strict entries
 * gate themselves on current-session availability while session-maybe
 * entries retain identity. Pure component: everything arrives
 * through the three framework shares — zero cordis or framework imports,
 * zero self-made hooks.
 */
import { useCallback, useEffect, useLayoutEffect, useRef, useState } from 'react'
import type { ReactNode } from 'react'
import type { PropsRenderSlots, PropsRuntime, PropsStore } from '@deepseek-ai/dsh-client-ui-slots'
import { dshEmbedded } from '@deepseek-ai/dsh-client-runtime/client'
import {
  clampWidth, computeColumns, CENTER_MIN, DETAILS_DEFAULT, DETAILS_MAX, DETAILS_MIN,
  SIDEBAR_AUTO_COLLAPSE, SIDEBAR_DEFAULT, SIDEBAR_MIN, SIDEBAR_MAX,
} from './columns.ts'
import {
  TERMINAL_MIN_HEIGHT, type createLayoutStore,
} from './stores.ts'
import css from './AppFrame.module.css'

const TERMINAL_CENTER_MIN_HEIGHT = 180

/** Full composed props: runtime share + child-slot render share + store share. */
export type AppFrameProps =
  & PropsRuntime<'root'>
  & PropsRenderSlots<'sidebar' | 'conversation' | 'details' | 'shell.bottom' | 'shell.overlay'>
  & PropsStore<ReturnType<typeof createLayoutStore>>

/** Center column grid item (session-body building block). */
function CenterColumn(props: { children?: ReactNode; hidden: boolean }) {
  return <div className={css.centerCol} data-center-column hidden={props.hidden}>{props.children}</div>
}

/** Details column grid item. */
function DetailsColumn(props: { children?: ReactNode; overlayWidth?: number }) {
  return <div className={css.detailsCol} data-details-column style={{ width: props.overlayWidth }}>{props.children}</div>
}

/**
 * One axis-aware drag handle with pointer capture and rAF-throttled deltas.
 * `side` keys the cursor and hover affordance for the owned panel edge.
 */
function DragHandle(props: {
  side: 'sidebar' | 'details' | 'terminal'
  position: number
  onStart: () => void
  onDrag: (delta: number) => void
  onEnd: () => void
}) {
  const [dragging, setDragging] = useState(false)
  const origin = useRef(0)
  const latest = useRef(0)
  const frame = useRef<number | null>(null)
  const active = useRef(false)
  const callbacks = useRef({ onStart: props.onStart, onDrag: props.onDrag, onEnd: props.onEnd })
  callbacks.current = { onStart: props.onStart, onDrag: props.onDrag, onEnd: props.onEnd }

  const onPointerDown = useCallback((e: React.PointerEvent<HTMLDivElement>) => {
    e.preventDefault()
    e.currentTarget.setPointerCapture(e.pointerId)
    const point = props.side === 'terminal' ? e.clientY : e.clientX
    origin.current = point
    active.current = true
    latest.current = point
    callbacks.current.onStart()
    setDragging(true)
  }, [props.side])
  const onPointerMove = useCallback((e: React.PointerEvent<HTMLDivElement>) => {
    if (!active.current || !e.currentTarget.hasPointerCapture(e.pointerId)) return
    latest.current = props.side === 'terminal' ? e.clientY : e.clientX
    frame.current ??= requestAnimationFrame(() => {
      frame.current = null
      callbacks.current.onDrag(latest.current - origin.current)
    })
  }, [props.side])
  const onPointerUp = useCallback((e: React.PointerEvent<HTMLDivElement>) => {
    if (!active.current) return
    active.current = false
    if (e.currentTarget.hasPointerCapture(e.pointerId)) e.currentTarget.releasePointerCapture(e.pointerId)
    if (frame.current !== null) { cancelAnimationFrame(frame.current); frame.current = null }
    callbacks.current.onDrag(latest.current - origin.current)
    setDragging(false)
    callbacks.current.onEnd()
  }, [])

  useEffect(() => () => {
    if (frame.current !== null) cancelAnimationFrame(frame.current)
  }, [])

  return (
    <div
      className={css.handle}
      style={props.side === 'terminal' ? { top: props.position } : { left: props.position }}
      data-side={props.side}
      data-axis={props.side === 'terminal' ? 'y' : 'x'}
      data-dragging={dragging || undefined}
      onPointerDown={onPointerDown}
      onPointerMove={onPointerMove}
      onPointerUp={onPointerUp}
      onPointerCancel={onPointerUp}
      onLostPointerCapture={onPointerUp}
    />
  )
}

/** The three-column frame (see module doc). */
export function AppFrame({
  useStore,
  useSessions,
  actions,
  renderSlot,
}: AppFrameProps) {
  const panels = useStore(s => s)
  // WangH owns the outer navigation column.  Read this once per render so a
  // host can enable embedded mode before boot (the normal path) and tests or
  // a shell transition can still rerender deterministically.
  const embedded = dshEmbedded()
  const currentSession = useSessions(s => s.current)
  const detailsSession = useSessions((s) => {
    const current = s.current
    return current !== undefined && (embedded || s.byId[current]?.blank === false)
      ? current
      : undefined
  })
  const frameRef = useRef<HTMLDivElement | null>(null)
  const [viewport, setViewport] = useState(() => ({
    width: window.innerWidth,
    height: window.innerHeight,
  }))

  const lastSession = useRef(detailsSession)
  useLayoutEffect(() => {
    if (detailsSession === undefined) return
    if (!embedded && lastSession.current !== undefined && lastSession.current !== detailsSession) {
      actions.closeDetails()
    }
    lastSession.current = detailsSession
  }, [actions, detailsSession, embedded])

  // Track the frame's own box (not the window): rAF-throttled ResizeObserver.
  useEffect(() => {
    const el = frameRef.current
    /* v8 ignore next -- the ref is always attached by effect time: the frame div renders unconditionally. */
    if (el === null) return
    let raf: number | null = null
    const observer = new ResizeObserver(() => {
      raf ??= requestAnimationFrame(() => {
        raf = null
        const { width, height } = el.getBoundingClientRect()
        if (width > 0 && height > 0) {
          setViewport(current => current.width === width && current.height === height
            ? current
            : { width, height })
        }
      })
    })
    observer.observe(el)
    return () => {
      observer.disconnect()
      if (raf !== null) cancelAnimationFrame(raf)
    }
  }, [])

  // Narrow viewports auto-collapse the sidebar; the store mirror keeps
  // toggleSidebar's semantics right (narrow toggles flip the manual
  // re-expand override, stores.ts). Collapsed is decided here, so the
  // solver stays breakpoint-free: a narrow re-expand passes the preference
  // (or the default when the wide preference is closed) and the center
  // absorbs the squeeze.
  const narrow = viewport.width < SIDEBAR_AUTO_COLLAPSE
  useEffect(() => { actions.setNarrow(narrow) }, [actions, narrow])
  const sidebarCollapsed = embedded || (narrow ? !panels.narrowExpanded : panels.sidebar === 0)
  const sidebarPreference = sidebarCollapsed
    ? 0
    : panels.sidebar === 0 ? SIDEBAR_DEFAULT : panels.sidebar
  const cols = computeColumns(
    viewport.width,
    sidebarPreference,
    detailsSession === undefined ? 0 : panels.details,
    { sidebarHidden: embedded, preferDetails: embedded },
  )
  const conversationHidden = embedded && cols.details > 0 && cols.center === 0
  const colsRef = useRef(cols)
  colsRef.current = cols
  // A narrow shell can leave less than CENTER_MIN + DETAILS_MIN. Keep the
  // concession chain for normal columns, but never turn an explicitly opened
  // panel into an invisible zero-width column: use a right-side overlay.
  const detailsOverlay = detailsSession !== undefined
    && panels.details !== 0
    && cols.details === 0
  const displayedDetails = detailsOverlay
    ? Math.min(viewport.width, clampWidth(panels.details, DETAILS_MIN, DETAILS_MAX))
    : cols.details
  const displayedDetailsRef = useRef(displayedDetails)
  displayedDetailsRef.current = displayedDetails
  const terminalOpen = currentSession !== undefined && panels.terminalOpen
  const terminalMaxHeight = Math.max(
    TERMINAL_MIN_HEIGHT,
    viewport.height - TERMINAL_CENTER_MIN_HEIGHT,
  )
  const terminalHeight = Math.min(panels.terminalHeight, terminalMaxHeight)

  // The drag base is the rendered width captured at drag start (grabbing a
  // concession-clamped panel must not jump back to the stored preference);
  // it stays frozen for the whole gesture so dx deltas do not compound.
  const sidebarBase = useRef(0)
  const detailsBase = useRef(0)
  const terminalBase = useRef(0)
  // Track-level transitions pause for the whole gesture: eased tracks would
  // detach the column edge from the pointer (AppFrame.module.css).
  const [dragging, setDragging] = useState(false)
  const pendingSize = useRef<{ side: 'sidebar' | 'details' | 'terminal'; value: number } | null>(null)
  useLayoutEffect(() => {
    if (!dragging) return
    const root = document.documentElement
    if (root.hasAttribute('data-sidebar-resizing')) return
    root.setAttribute('data-sidebar-resizing', '')
    return () => root.removeAttribute('data-sidebar-resizing')
  }, [dragging])
  const onDragEnd = useCallback(() => {
    const pending = pendingSize.current
    pendingSize.current = null
    if (pending?.side === 'sidebar') actions.setSidebar(pending.value)
    else if (pending?.side === 'details') actions.setDetails(pending.value, embedded ? viewport.width : DETAILS_MAX)
    else if (pending?.side === 'terminal') actions.setTerminalHeight(pending.value)
    setDragging(false)
  }, [actions, embedded, viewport.width])
  const onSidebarStart = useCallback(() => { sidebarBase.current = colsRef.current.sidebar; setDragging(true) }, [])
  const onDetailsStart = useCallback(() => { detailsBase.current = displayedDetailsRef.current; setDragging(true) }, [])
  const onTerminalStart = useCallback(() => { terminalBase.current = terminalHeight; setDragging(true) }, [terminalHeight])
  // DSH-better-sidebar's drag approach: paint geometry per frame, commit once on release.
  const paintColumns = useCallback((sidebar: number, details: number) => {
    const element = frameRef.current
    if (element === null) return
    const next = computeColumns(viewport.width, sidebar, details, { sidebarHidden: embedded, preferDetails: embedded })
    element.style.gridTemplateColumns = embedded ? `minmax(0, 1fr) ${next.details}px` : `${next.sidebar}px minmax(0, 1fr) ${next.details}px`
    const overlay = detailsOverlay ? Math.min(viewport.width, details) : next.details
    const detailsColumn = element.querySelector<HTMLElement>('[data-details-column]')
    if (detailsOverlay && detailsColumn !== null) detailsColumn.style.width = `${overlay}px`
    const center = element.querySelector<HTMLElement>('[data-center-column]')
    if (center !== null) center.hidden = embedded && next.center === 0
    const sidebarHandle = element.querySelector<HTMLElement>('[data-side="sidebar"]')
    const detailsHandle = element.querySelector<HTMLElement>('[data-side="details"]')
    if (sidebarHandle !== null) sidebarHandle.style.left = `${next.sidebar}px`
    if (detailsHandle !== null) detailsHandle.style.left = `${viewport.width - overlay}px`
  }, [detailsOverlay, embedded, viewport.width])
  const onSidebarDrag = useCallback((dx: number) => {
    const value = clampWidth(sidebarBase.current + dx, SIDEBAR_MIN, SIDEBAR_MAX)
    pendingSize.current = { side: 'sidebar', value }
    paintColumns(value, panels.details)
  }, [paintColumns, panels.details])
  const onDetailsDrag = useCallback((dx: number) => {
    const value = clampWidth(detailsBase.current - dx, DETAILS_MIN, embedded ? viewport.width : DETAILS_MAX)
    pendingSize.current = { side: 'details', value }
    paintColumns(sidebarPreference, value)
  }, [paintColumns, sidebarPreference, embedded, viewport.width])
  const toggleConversation = (): void => {
    if (!conversationHidden) {
      actions.setDetails(viewport.width, viewport.width)
    } else if (viewport.width < CENTER_MIN + DETAILS_MIN) {
      actions.closeDetails()
    } else {
      actions.setDetails(Math.min(DETAILS_DEFAULT, Math.floor(viewport.width / 2), viewport.width - CENTER_MIN), viewport.width)
    }
  }
  const onTerminalDrag = useCallback((dy: number) => {
    const value = Math.max(TERMINAL_MIN_HEIGHT, Math.min(terminalMaxHeight, terminalBase.current - dy))
    pendingSize.current = { side: 'terminal', value }
    if (frameRef.current !== null) frameRef.current.style.gridTemplateRows = `minmax(0, 1fr) ${value}px`
    const handle = frameRef.current?.querySelector<HTMLElement>('[data-side="terminal"]')
    if (handle != null) handle.style.top = `${viewport.height - value}px`
  }, [terminalMaxHeight, viewport.height])

  return (
    <div
      ref={frameRef}
      className={css.frame}
      style={{
        gridTemplateColumns: embedded
          ? `minmax(0, 1fr) ${cols.details}px`
          : `${cols.sidebar}px minmax(0, 1fr) ${cols.details}px`,
        ...(terminalOpen
          ? { gridTemplateRows: `minmax(0, 1fr) ${String(terminalHeight)}px` }
          : {}),
      }}
      data-embedded={embedded || undefined}
      data-sidebar-collapsed={sidebarCollapsed || undefined}
      data-details-collapsed={displayedDetails === 0 || undefined}
      data-details-overlay={detailsOverlay || undefined}
      data-conversation-hidden={conversationHidden || undefined}
      data-terminal-open={terminalOpen || undefined}
      data-dragging={dragging || undefined}
    >
      {!embedded && <div className={css.sidebarCol}>
        {/* Render-site slot call with live concession output: a closed
            sidebar keeps the mounted slot at the compact-rail width, and the
            component sees its rendered state as owner params decided here
            (collapsed follows the resolved rail, so a derived auto-collapse
            renders the rail UI too). */}
        {renderSlot('sidebar', {
          collapsed: sidebarCollapsed,
          width: cols.sidebar,
        })}
      </div>}
      <>
        {/* Both column occupants stay at fixed tree positions from first
            paint — no loading gate: a bare status line reads worse than
            the shell's own pending rendering. The conversation
            is session-maybe; the strict details entry naturally renders
            empty while no session is current. */}
        <CenterColumn hidden={conversationHidden}>{renderSlot('conversation', {})}</CenterColumn>
        {displayedDetails > 0 && (
          <DetailsColumn {...(detailsOverlay ? { overlayWidth: displayedDetails } : {})}>
            {renderSlot('details', embedded ? { conversationHidden, toggleConversation } : {})}
          </DetailsColumn>
        )}
      </>
      <div
        className={css.bottomRow}
        data-shell-bottom=""
        hidden={!terminalOpen}
        aria-hidden={!terminalOpen}
      >
        {renderSlot('shell.bottom', { open: terminalOpen })}
      </div>
      <div className={css.overlayLayer} data-shell-overlay>
        {renderSlot('shell.overlay', {})}
      </div>
      {/* The collapsed rail is fixed-width: no resize handle while closed. */}
      {!embedded && !sidebarCollapsed && <DragHandle side="sidebar" position={cols.sidebar} onStart={onSidebarStart} onDrag={onSidebarDrag} onEnd={onDragEnd} />}
      {displayedDetails > 0 && <DragHandle side="details" position={viewport.width - displayedDetails} onStart={onDetailsStart} onDrag={onDetailsDrag} onEnd={onDragEnd} />}
      {terminalOpen && <DragHandle side="terminal" position={viewport.height - terminalHeight} onStart={onTerminalStart} onDrag={onTerminalDrag} onEnd={onDragEnd} />}
    </div>
  )
}
