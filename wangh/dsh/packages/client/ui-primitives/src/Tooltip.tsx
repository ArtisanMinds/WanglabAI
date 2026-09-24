// Hover/focus label bubble, fitted to the viewport from its observed size.
// The anchor is the child element itself (cloneElement, no wrapper node), so
// attaching a tooltip never changes the anchor's layout context. The bubble is
// position:fixed and coordinates come from the anchor's rect at show time, so
// it escapes ancestor overflow clipping (the sidebar rail clips its column)
// through a portal, including inside transformed or frosted toolbars.

import { cloneElement, createContext, useCallback, useContext, useEffect, useRef, useState } from 'react'
import { createPortal } from 'react-dom'
import type { FocusEventHandler, MouseEventHandler, MutableRefObject, PointerEventHandler, ReactElement, Ref } from 'react'
import css from './Tooltip.module.css'

/** Bubble placement relative to the anchor. */
export type TooltipSide = 'right' | 'left' | 'bottom' | 'top'

// Reused from upstream Tooltip: only the innermost hovered hint is visible.
const TooltipSuppression = createContext<((suppressed: boolean) => void) | null>(null)

/** Props Tooltip injects into its anchor child; the child's own handlers are chained ahead of the tooltip's. */
interface AnchorProps {
  ref?: Ref<HTMLElement> | undefined
  onMouseEnter?: MouseEventHandler | undefined
  onMouseLeave?: MouseEventHandler | undefined
  onFocus?: FocusEventHandler | undefined
  onBlur?: FocusEventHandler | undefined
  onPointerDown?: PointerEventHandler | undefined
  onClick?: MouseEventHandler | undefined
}

type TooltipLabel = string | (() => string)

/**
 * Attach a hover/focus tooltip to an anchor element.
 * @param props.label - bubble text, or a resolver evaluated only while the bubble is visible.
 * @param props.side - placement relative to the anchor (default 'right').
 * @param props.delayMs - hover delay in milliseconds; keyboard focus remains immediate.
 * @param props.disabled - suppress the bubble while true; the anchor renders identically so
 * toggling never remounts it (which would cut its CSS transitions).
 * @param props.maxWidth - bubble width cap in pixels, for labels long enough that the default
 * half-viewport cap would render a slab wider than the surface the anchor sits on.
 * @param props.children - a single anchor element; its own ref (callback or object) is forwarded alongside the tooltip's.
 * @returns the cloned anchor plus a portaled bubble, fitted from its observed size.
 */
export function Tooltip({ label, side = 'right', delayMs = 0, disabled = false, maxWidth, children }: { label: TooltipLabel; side?: TooltipSide; delayMs?: number; disabled?: boolean; maxWidth?: number; children: ReactElement<AnchorProps> }) {
  const anchor = useRef<HTMLElement | null>(null)
  // React 18 keeps the element's ref outside props; forward it so wrapping an
  // anchor in Tooltip never silently severs the owner's ref.
  const childRef = (children as ReactElement<AnchorProps> & { ref?: Ref<HTMLElement> }).ref
  const mergedRef = useCallback((el: HTMLElement | null) => {
    anchor.current = el
    if (typeof childRef === 'function') childRef(el)
    else if (childRef != null) (childRef as MutableRefObject<HTMLElement | null>).current = el
  }, [childRef])
  // The anchor's edges rather than final coordinates: a vertical flip has to
  // re-derive the bubble's own top from the opposite edge.
  const [pos, setPos] = useState<{ x: number; left: number; right: number; top: number; bottom: number } | null>(null)
  const bubble = useRef<HTMLSpanElement | null>(null)
  const resolvedLabel = pos === null
    ? null
    : typeof label === 'function' ? label() : label
  const y = pos === null
    ? 0
    : side === 'right' || side === 'left'
      ? pos.top + (pos.bottom - pos.top) / 2
      : side === 'top' ? pos.top - 8 : pos.bottom + 8
  const x = pos === null ? 0 : side === 'left' ? pos.left - 10 : pos.x
  const suppressAncestors = useContext(TooltipSuppression)
  const [suppressed, setSuppressed] = useState(false)
  const announce = useCallback((active: boolean) => { suppressAncestors?.(active) }, [suppressAncestors])
  const visible = pos !== null && !disabled

  // Upstream c92d5ebe18: fitting uses the observed border box, avoiding a
  // synchronous layout read after writing coordinates. Keep WangH's left
  // placement and vertical clamp for hints inside the mode menu.
  useEffect(() => {
    const el = bubble.current
    if (pos === null || !visible || suppressed || el === null) return
    const edgeMargin = 12
    let size: ResizeObserverSize | undefined
    const fit = () => {
      if (size === undefined) return
      const { inlineSize: width, blockSize: height } = size
      let placement = side
      if (side === 'right' || side === 'left') {
        const fitsRight = pos.right + 10 + width <= window.innerWidth - edgeMargin
        const fitsLeft = pos.left - 10 - width >= edgeMargin
        if (side === 'right' && !fitsRight && fitsLeft) placement = 'left'
        if (side === 'left' && !fitsLeft && fitsRight) placement = 'right'
      } else {
        const fitsBelow = pos.bottom + 8 + height <= window.innerHeight - edgeMargin
        const fitsAbove = pos.top - 8 - height >= edgeMargin
        if (side === 'bottom' && !fitsBelow && fitsAbove) placement = 'top'
        if (side === 'top' && !fitsAbove && fitsBelow) placement = 'bottom'
      }
      const offset = placement === 'right' ? 0 : placement === 'left' ? width : width / 2
      const anchorX = placement === 'left' ? pos.left - 10
        : placement === 'right' ? pos.right + 10 : pos.x
      const left = Math.max(edgeMargin, Math.min(anchorX - offset, window.innerWidth - edgeMargin - width))
      el.style.left = `${left + offset}px`
      let top = placement === 'top' ? pos.top - 8 : pos.bottom + 8
      if (placement === 'right' || placement === 'left') {
        top = Math.max(edgeMargin, Math.min((pos.top + pos.bottom - height) / 2,
          window.innerHeight - edgeMargin - height)) + height / 2
      }
      el.style.top = `${top}px`
      el.dataset.side = placement
      el.style.visibility = 'visible'
    }
    const observer = new ResizeObserver((entries) => {
      size = entries[0]?.borderBoxSize[0]
      fit()
    })
    observer.observe(el, { box: 'border-box' })
    window.addEventListener('resize', fit)
    return () => {
      observer.disconnect()
      window.removeEventListener('resize', fit)
    }
  }, [pos, side, suppressed, visible])
  useEffect(() => {
    announce(visible)
    return () => { announce(false) }
  }, [announce, visible])
  useEffect(() => {
    if (!visible) return
    const dismiss = (): void => { setPos(null) }
    const escape = (event: KeyboardEvent): void => { if (event.key === 'Escape') dismiss() }
    window.addEventListener('scroll', dismiss, true)
    window.addEventListener('pointerdown', dismiss, true)
    window.addEventListener('keydown', escape)
    return () => {
      window.removeEventListener('scroll', dismiss, true)
      window.removeEventListener('pointerdown', dismiss, true)
      window.removeEventListener('keydown', escape)
    }
  }, [visible])
  const showTimer = useRef<ReturnType<typeof setTimeout> | null>(null)
  // Hover and focus are independent triggers: the bubble hides only after
  // BOTH clear (hovering away from a focused anchor must not drop it).
  const triggers = useRef({ hover: false, focus: false })
  const pointerFocus = useRef(false)

  // Disabling mid-hover (e.g. clicking a rail control expands the sidebar)
  // must drop an already-visible bubble: no mouseleave fires.
  const cancelShow = useCallback(() => {
    if (showTimer.current === null) return
    clearTimeout(showTimer.current)
    showTimer.current = null
  }, [])
  useEffect(() => {
    if (disabled) {
      cancelShow()
      triggers.current = { hover: false, focus: false }
      setPos(null)
    }
    return cancelShow
  }, [cancelShow, disabled])

  const show = () => {
    if (disabled) return
    const el = anchor.current
    /* v8 ignore next -- the ref is attached by event time: events fire on the cloned anchor. */
    if (el === null) return
    const r = el.getBoundingClientRect()
    setPos({ x: side === 'right' || side === 'left' ? r.right + 10 : r.left + r.width / 2,
      left: r.left, right: r.right, top: r.top, bottom: r.bottom })
    announce(true)
  }
  const showAfterHoverDelay = () => {
    cancelShow()
    if (delayMs <= 0) {
      show()
      return
    }
    showTimer.current = setTimeout(() => {
      showTimer.current = null
      show()
    }, delayMs)
  }
  const hide = () => {
    cancelShow()
    if (!triggers.current.hover && !triggers.current.focus) setPos(null)
  }

  return (
    <TooltipSuppression.Provider value={setSuppressed}>
      {cloneElement(children, {
        ref: mergedRef,
        onMouseEnter: (e) => { children.props.onMouseEnter?.(e); triggers.current.hover = true; showAfterHoverDelay() },
        onMouseLeave: (e) => { children.props.onMouseLeave?.(e); triggers.current.hover = false; cancelShow(); setPos(null) },
        onPointerDown: (e) => {
          children.props.onPointerDown?.(e)
          pointerFocus.current = true
          cancelShow()
          setPos(null)
        },
        onClick: (e) => { children.props.onClick?.(e); triggers.current.focus = false; cancelShow(); setPos(null) },
        onFocus: (e) => {
          children.props.onFocus?.(e)
          triggers.current.focus = true
          cancelShow()
          if (pointerFocus.current) { pointerFocus.current = false; return }
          show()
        },
        onBlur: (e) => { children.props.onBlur?.(e); pointerFocus.current = false; triggers.current.focus = false; hide() },
      })}
      {visible && !suppressed && createPortal(
        <span
          ref={bubble}
          className={css.bubble}
          data-side={side}
          style={{ left: x, top: y, visibility: 'hidden', ...maxWidth === undefined ? {} : { maxWidth } }}
          role="tooltip"
        >
          {resolvedLabel}
        </span>,
        anchor.current?.ownerDocument.body ?? document.body,
      )}
    </TooltipSuppression.Provider>
  )
}
