/**
 * The conversation rewind confirmation popover (plain DOM, no React).
 *
 * Keyboard: ↑/↓ move focus across the step's ACTION buttons only (the two
 * modes, or the confirm button on the impact step), Enter activates the
 * focused button (native), Esc is the keyboard twin of the ghost back button
 * (impact step) and of cancel (modes step); the ghosts are never in the arrow
 * cycle. The listener runs in the document capture phase so the keys are
 * stolen from the composer while the popover is open.
 *
 * @module dsh-rewind/client/popover
 */

import type { SessionFace } from '@deepseek-ai/dsh-api-session-controller/client'
import type { RewindTarget } from './host-api.ts'
import type { RewindKey } from './locales.ts'
import { CLASS } from './styles.ts'

type Translate = (key: RewindKey, params?: Record<string, unknown>) => string

export interface PopoverOptions {
  readonly session: SessionFace
  /** The target message: its log seq, or its durable message id. */
  readonly target?: RewindTarget
  readonly preview: string
  /** The element the popover is positioned against (outside-click ignore target). */
  readonly anchor: HTMLElement
  /** Preferred side of the anchor; defaults to above. */
  readonly placement?: 'above' | 'below'
  readonly t: Translate
  /**
   * Execute one rewind in the given mode. The popover closes itself first;
   * the callback owns the preview/commit + composer-refill lifecycle (see
   * runRewindAndFill in rewind-flow.ts).
   */
  readonly onRewind?: (mode: 'conversation') => void
  /** Return the keyboard to this session's composer when the popover closes. */
  readonly focusComposer?: (sessionId: string) => void
  /** Pending variant: retract a pre-sent steering message (single-confirm flow). */
  readonly retract?: { readonly itemId: string; readonly text: string | null }
  /** Pending variant: executed after the retract confirm closes the popover. */
  readonly onRetract?: () => void
}

/*
 * The live popover's state. One popover exists at a time; closePopover clears
 * every reference, so an unload cannot retain an element, a session id or a
 * composer callback.
 */

/** The single live popover element, or null when closed. */
let popoverEl: HTMLElement | null = null

/** The trigger of the live popover, so its `aria-expanded` can be cleared. */
let popoverAnchor: HTMLElement | null = null

let disposeOutside: (() => void) | null = null

/** The session whose popover currently holds the keyboard, or null. */
let liveSessionId: string | null = null

/** The live popover's composer focus callback; cleared with the popover. */
let liveComposerFocus: ((sessionId: string) => void) | null = null

/** Announce that `anchor` now owns the popover. */
function markOpen(anchor: HTMLElement): void {
  popoverAnchor = anchor
  anchor.setAttribute('aria-expanded', 'true')
}

/** Clear the trigger's expanded state; safe when nothing is open. */
function markClosed(): void {
  popoverAnchor?.setAttribute('aria-expanded', 'false')
  popoverAnchor = null
}

/** Close the current popover, if any, handing the keyboard back to its composer. */
export function closePopover(): void {
  if (popoverEl !== null) {
    popoverEl.remove()
    popoverEl = null
  }
  if (disposeOutside !== null) {
    disposeOutside()
    disposeOutside = null
  }
  markClosed()
  const sessionId = liveSessionId
  liveSessionId = null
  const focus = liveComposerFocus
  liveComposerFocus = null
  if (sessionId !== null) {
    try {
      focus?.(sessionId)
    } catch {
      // Focus is presentation; the popover is already gone.
    }
  }
}

function el(tag: string, className: string, text?: string): HTMLElement {
  const node = document.createElement(tag)
  node.className = className
  if (text !== undefined) node.textContent = text
  return node
}

function modeOption(label: string, hint: string, onClick: () => void): HTMLButtonElement {
  const button = document.createElement('button')
  button.type = 'button'
  button.className = CLASS.popoverOption
  button.append(el('span', CLASS.popoverOptionLabel, label), el('span', CLASS.popoverOptionHint, hint))
  button.addEventListener('click', onClick)
  return button
}

function focusableButtons(root: HTMLElement): HTMLButtonElement[] {
  return Array.from(root.querySelectorAll<HTMLButtonElement>('button')).filter(button => !button.disabled && !button.classList.contains(CLASS.popoverGhost))
}

function focusFirst(root: HTMLElement): void { focusableButtons(root)[0]?.focus() }

function moveFocus(root: HTMLElement, dir: 1 | -1): void {
  const buttons = focusableButtons(root)
  if (buttons.length === 0) return
  const index = buttons.indexOf(document.activeElement as HTMLButtonElement)
  buttons[(index < 0 ? (dir === 1 ? 0 : buttons.length - 1) : (index + dir + buttons.length) % buttons.length)]?.focus()
}

function moveFocusByKey(root: HTMLElement, event: KeyboardEvent): boolean {
  if (event.key !== 'ArrowDown' && event.key !== 'ArrowUp') return false
  event.preventDefault(); event.stopPropagation(); moveFocus(root, event.key === 'ArrowDown' ? 1 : -1); return true
}

/**
 * One mounted popover shell: append, CSS-anchor placement, outside-click close,
 * and the capture-phase ↑/↓/Esc keys (Esc is delegated to the caller's handler
 * so the mode flow keeps its step-aware back/cancel behavior).
 */
interface PopoverShell {
  /** Re-run the script placement after a content render. */
  readonly recheck: () => void
  /** Remove the popover and its listeners (closePopover also does this). */
  readonly dispose: () => void
}

/**
 * Mount the popover chrome around `root`.
 *
 * Placement is a script measurement of the trigger and the panel: the shell
 * picks the preferred side once and follows the trigger on scroll and resize,
 * keeping the panel's horizontal edge inside the window. The shell also owns
 * dismissal.
 */
function mountShell(root: HTMLElement, anchor: HTMLElement, onKeyDown: (event: KeyboardEvent) => void, placement: 'above' | 'below' = 'above'): PopoverShell {
  const margin = 12
  const gap = 4
  const preferBelow = placement === 'below'
  /** The side picked on open; scrolling must not flip the panel across the trigger. */
  let side: 'above' | 'below' | null = null

  /** Place the panel on the chosen side, keeping its horizontal edge in the window. */
  const position = (): void => {
    if (!root.isConnected) return
    if (!anchor.isConnected) {
      if (popoverEl === root) closePopover()
      return
    }
    const trigger = anchor.getBoundingClientRect()
    const height = root.offsetHeight
    const width = root.offsetWidth
    if (side === null) {
      const fitsBelow = trigger.bottom + gap + height <= window.innerHeight
      const fitsAbove = trigger.top - gap - height >= 0
      side = preferBelow
        ? (fitsBelow || !fitsAbove ? 'below' : 'above')
        : (fitsAbove || !fitsBelow ? 'above' : 'below')
    }
    const top = side === 'below' ? trigger.bottom + gap : trigger.top - gap - height
    const maxLeft = Math.max(margin, window.innerWidth - margin - width)
    root.style.top = `${Math.round(top)}px`
    root.style.left = `${Math.round(Math.min(Math.max(trigger.left, margin), maxLeft))}px`
  }

  let frame = 0
  /** Coalesce scroll/resize/observer bursts into one position write per frame. */
  const schedule = (): void => {
    if (typeof requestAnimationFrame !== 'function') {
      position()
      return
    }
    if (frame !== 0) return
    frame = requestAnimationFrame(() => {
      frame = 0
      position()
    })
  }
  /** The panel's own list scrolls on its own; only page movement moves the trigger. */
  const onScroll = (event: Event): void => {
    if (event.target instanceof Node && root.contains(event.target)) return
    schedule()
  }

  const onPointerDown = (event: PointerEvent): void => {
    const target = event.target as Node | null
    if (root.contains(target) || anchor.contains(target)) return
    closePopover()
  }
  // Capture phase on document: fires before the harness's React handlers, so
  // ↑/↓/Esc are stolen from the composer while the popover is open (ArrowUp
  // is input-history recall). Enter needs no handling: a focused button
  // activates natively.
  const deferred = setTimeout(() => {
    document.addEventListener('pointerdown', onPointerDown)
    document.addEventListener('keydown', onKeyDown, true)
  }, 0)

  document.body.append(root)
  position()
  const observer = typeof ResizeObserver === 'undefined' ? null : new ResizeObserver(() => { schedule() })
  observer?.observe(root)
  window.addEventListener('scroll', onScroll, true)
  window.addEventListener('resize', schedule)

  const dispose = (): void => {
    clearTimeout(deferred)
    document.removeEventListener('pointerdown', onPointerDown)
    document.removeEventListener('keydown', onKeyDown, true)
    window.removeEventListener('scroll', onScroll, true)
    window.removeEventListener('resize', schedule)
    observer?.disconnect()
    if (frame !== 0) cancelAnimationFrame(frame)
  }
  return { recheck: position, dispose }
}

/**
 * Open the pending-retract popover: a single-confirm dialog for one pre-sent
 * steering message. No mode selection and no impact preview — the message has
 * never been processed, so there are no files to restore and nothing to choose.
 * Confirm closes the popover and hands off to `onRetract` (the queue removal +
 * composer refill in retract.ts).
 */
function openRetractPopover(opts: PopoverOptions): void {
  const { preview, anchor, t, retract, onRetract } = opts
  if (retract === undefined || onRetract === undefined) return
  markOpen(anchor)

  const root = el('div', CLASS.popover)
  root.setAttribute('role', 'dialog')
  root.setAttribute('aria-label', t('popover.retract.title'))

  const onKeyDown = (event: KeyboardEvent): void => {
    if (moveFocusByKey(root, event)) return
    if (event.key === 'Escape') {
      event.preventDefault()
      event.stopPropagation()
      closePopover()
    }
  }

  const previewText = preview.length > 0 ? preview : t('popover.noText')
  const actions = el('div', CLASS.popoverActions)
  const confirm = document.createElement('button')
  confirm.type = 'button'
  confirm.className = CLASS.popoverPrimary
  confirm.textContent = t('popover.confirm')
  confirm.addEventListener('click', () => {
    closePopover()
    onRetract()
  })
  const cancel = document.createElement('button')
  cancel.type = 'button'
  cancel.className = CLASS.popoverGhost
  cancel.textContent = t('popover.cancel')
  cancel.addEventListener('click', closePopover)
  actions.append(confirm, cancel)
  root.replaceChildren(
    el('div', CLASS.popoverTitle, t('popover.retract.title')),
    el('div', CLASS.popoverTarget, t('popover.retract.target', { preview: previewText })),
    el('div', CLASS.popoverImpact, t('popover.retract.hint')),
    actions,
  )

  const shell = mountShell(root, anchor, onKeyDown, opts.placement ?? 'above')
  popoverEl = root
  disposeOutside = shell.dispose
  focusFirst(root)
}

/** Open the conversation rewind confirmation popover anchored near the trigger. */
export function openPopover(opts: PopoverOptions): void {
  closePopover()
  if (opts.retract !== undefined) {
    if (opts.onRetract === undefined) return
    liveSessionId = opts.session.sessionId
    liveComposerFocus = opts.focusComposer ?? null
    openRetractPopover(opts)
    return
  }
  const { target, preview, anchor, t } = opts
  const onRewind = opts.onRewind
  if (target === undefined || onRewind === undefined) return
  liveSessionId = opts.session.sessionId
  liveComposerFocus = opts.focusComposer ?? null
  markOpen(anchor)
  const root = el('div', CLASS.popover)
  root.setAttribute('role', 'dialog')
  root.setAttribute('aria-label', t('popover.title'))
  const previewText = preview.length > 0 ? preview : t('popover.noText')
  const rewind = modeOption(t('popover.chat'), t('popover.chat.hint'), () => {
    closePopover()
    onRewind('conversation')
  })
  const cancel = document.createElement('button')
  cancel.type = 'button'
  cancel.className = CLASS.popoverGhost
  cancel.textContent = t('popover.cancel')
  cancel.addEventListener('click', closePopover)
  const actions = el('div', CLASS.popoverActions)
  actions.append(cancel)
  root.replaceChildren(
    el('div', CLASS.popoverTitle, t('popover.title')),
    el('div', CLASS.popoverTarget, previewText),
    rewind,
    actions,
  )
  const onKeyDown = (event: KeyboardEvent): void => {
    if (moveFocusByKey(root, event)) return
    if (event.key === 'Escape') { event.preventDefault(); event.stopPropagation(); closePopover() }
  }
  const shell = mountShell(root, anchor, onKeyDown, opts.placement ?? 'above')
  popoverEl = root
  disposeOutside = shell.dispose
  focusFirst(root)
}

