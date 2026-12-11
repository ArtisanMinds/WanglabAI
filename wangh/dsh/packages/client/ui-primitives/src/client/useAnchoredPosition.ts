/**
 * Keep a fixed-position floating element anchored to a trigger.
 *
 * A portaled panel is positioned from its anchor's viewport rect, which stops
 * being true the moment anything scrolls or the window resizes. This owns that
 * one concern: measure the anchor, offset the panel beside its requested edge, clamp
 * the result inside the visible viewport, and re-run on scroll (capture phase, so
 * scrollers nested inside the page are caught too), on resize, and on the
 * panel's and anchor's size changes while the element is open.
 * @module @deepseek-ai/dsh-client-ui-primitives/useAnchoredPosition
 */

import { useLayoutEffect, useState, type CSSProperties, type RefObject } from 'react'
import { overlayTopMargin } from './overlay-top-margin.ts'

type AnchorSide = 'top' | 'bottom' | 'left' | 'right'

/** Detect browser engines that need JavaScript placement for CSS anchor overlays. */
export function needsAnchorPositionFallback(): boolean {
  return typeof CSS !== 'undefined' && (!CSS.supports('top', 'anchor(bottom)')
    || !CSS.supports('position-area', 'block-end')
    || !CSS.supports('position-try-fallbacks', 'flip-block'))
}

/** Inputs for {@link useAnchoredPosition}. */
export interface AnchoredPositionOptions {
  /** Whether the panel is mounted and should track its anchor. */
  open: boolean
  /** Element whose viewport rect anchors the panel. */
  anchorRef: RefObject<HTMLElement | null>
  /** Body-portaled, fixed-position panel; its ancestors must not establish a containing block. */
  panelRef: RefObject<HTMLElement | null>
  /** Re-measure when a virtual list changes the element stored in its anchor ref. */
  anchorKey?: string | number | HTMLElement | null
  /** Which anchor edge the panel hangs from; defaults to `bottom`. */
  side?: AnchorSide
  /** Alternate edges to try, in order, before clamping to the viewport. */
  fallbackSides?: readonly AnchorSide[] | undefined
  /** Alignment along the anchor edge; defaults to `start`. */
  align?: 'start' | 'end' | 'center'
  /** Distance kept between the anchor edge named by `side` and the panel. */
  gap: number
  /** Minimum viewport inset; desktop frame clearance can increase the top inset. */
  margin: number
  /** Reserve desktop frame clearance in addition to the margin; false keeps only the viewport margin. Defaults to true. */
  frameClearance?: boolean
  /** Host-supplied client rect; null hides the panel until the anchor is available. */
  getAnchorRect?: () => DOMRect | null
  /** Re-measure a committed content change before paint. */
  layoutKey?: string | number
  /** Minimum panel width follows the anchor, bounded by the visible viewport. */
  minWidthFromAnchor?: boolean
}

/**
 * Keep a fixed panel aligned and constrained to the visible viewport.
 * Panel CSS consumes `--dsh-anchored-max-width` and `--dsh-anchored-max-height` for size limits.
 * The hook owns those inline variables and optional min-width while open, restoring them on cleanup.
 * @param options - Open state, element refs, placement, and optional host rect or content change key.
 * @returns Fixed left/top coordinates, or null while closed or awaiting an anchor; the first measurement completes before paint.
 */
export function useAnchoredPosition(options: AnchoredPositionOptions): CSSProperties | null {
  const { open, anchorRef, panelRef, anchorKey, side = 'bottom', fallbackSides, align = 'start', gap, margin,
    getAnchorRect, layoutKey, minWidthFromAnchor = false, frameClearance = true } = options
  const [position, setPosition] = useState<CSSProperties | null>(null)
  useLayoutEffect(() => {
    if (!open) {
      setPosition(null)
      return
    }
    const anchor = anchorRef.current
    const panel = panelRef.current
    if (anchor === null || panel === null) return
    const win = anchor.ownerDocument.defaultView
    if (win === null) return
    const viewport = win.visualViewport
    // WebKit client rects use the visual origin; viewport-fixed CSS uses the layout origin.
    const visualOrigin = typeof win.CSS !== 'undefined' && win.CSS.supports('-webkit-backdrop-filter', 'none')
    const properties = ['--dsh-anchored-max-width', '--dsh-anchored-max-height', ...minWidthFromAnchor ? ['min-width'] : []]
    const previous = properties.map(name => [name, panel.style.getPropertyValue(name), panel.style.getPropertyPriority(name)] as const)
    let active = true
    let lastRect: Pick<DOMRect, 'x' | 'y' | 'width' | 'height'> | null = null
    const readRect = () => getAnchorRect === undefined ? anchor.getBoundingClientRect() : getAnchorRect()
    const place = (rect: DOMRect | null): void => {
      lastRect = rect === null ? null : { x: rect.x, y: rect.y, width: rect.width, height: rect.height }
      let next: CSSProperties | null = null
      if (rect !== null) {
        const x = viewport?.offsetLeft ?? 0
        const y = viewport?.offsetTop ?? 0
        const width = viewport?.width ?? (anchor.ownerDocument.documentElement.clientWidth || win.innerWidth)
        const height = viewport?.height ?? (anchor.ownerDocument.documentElement.clientHeight || win.innerHeight)
        const topMargin = frameClearance ? overlayTopMargin(margin, rect, gap) : margin
        const maxWidth = Math.max(0, width - margin * 2)
        panel.style.setProperty('--dsh-anchored-max-width', `${maxWidth}px`)
        panel.style.setProperty('--dsh-anchored-max-height', `${Math.max(0, height - topMargin - margin)}px`)
        if (minWidthFromAnchor) panel.style.minWidth = `${Math.min(rect.width, maxWidth)}px`
        const panelWidth = panel.offsetWidth
        const panelHeight = panel.offsetHeight
        const offsetX = visualOrigin ? x : 0
        const offsetY = visualOrigin ? y : 0
        const viewLeft = x + margin
        const viewTop = y + topMargin
        const viewRight = x + width - margin
        const viewBottom = y + height - margin
        const fits = (edge: AnchorSide): boolean => {
          switch (edge) {
            case 'left': return rect.left + offsetX - gap - panelWidth >= viewLeft
            case 'right': return rect.right + offsetX + gap + panelWidth <= viewRight
            case 'top': return rect.top + offsetY - gap - panelHeight >= viewTop
            case 'bottom': return rect.bottom + offsetY + gap + panelHeight <= viewBottom
          }
        }
        const placement = fallbackSides === undefined || fits(side) ? side : fallbackSides.find(fits) ?? side
        const horizontal = placement === 'left' || placement === 'right'
        const left = offsetX + (horizontal
          ? placement === 'left' ? rect.left - gap - panelWidth : rect.right + gap
          : align === 'end' ? rect.right - panelWidth : align === 'center' ? rect.left + (rect.width - panelWidth) / 2 : rect.left)
        const top = offsetY + (horizontal
          ? align === 'end' ? rect.bottom - panelHeight : align === 'center' ? rect.top + (rect.height - panelHeight) / 2 : rect.top
          : placement === 'top' ? rect.top - gap - panelHeight : rect.bottom + gap)
        next = {
          left: Math.max(viewLeft, Math.min(left, viewRight - panelWidth)),
          top: Math.max(viewTop, Math.min(top, viewBottom - panelHeight)),
        }
      }
      setPosition(current => current?.left === next?.left && current?.top === next?.top ? current : next)
    }
    const update = (): void => {
      if (!active) return
      place(readRect())
    }
    update()
    win.addEventListener('scroll', update, true)
    win.addEventListener('resize', update)
    viewport?.addEventListener('scroll', update)
    viewport?.addEventListener('resize', update)
    const observer = typeof ResizeObserver === 'undefined' ? null : new ResizeObserver(update)
    observer?.observe(anchor)
    observer?.observe(panel)
    // Transforms and surrounding layout can move an anchor without resizing either element.
    let frame = 0
    const track = (): void => {
      if (!active) return
      const rect = readRect()
      if (rect?.x !== lastRect?.x || rect?.y !== lastRect?.y
        || rect?.width !== lastRect?.width || rect?.height !== lastRect?.height) place(rect)
      frame = win.requestAnimationFrame(track)
    }
    frame = win.requestAnimationFrame(track)
    return () => {
      active = false
      win.cancelAnimationFrame(frame)
      observer?.disconnect()
      win.removeEventListener('scroll', update, true)
      win.removeEventListener('resize', update)
      viewport?.removeEventListener('scroll', update)
      viewport?.removeEventListener('resize', update)
      for (const [name, value, priority] of previous) panel.style.setProperty(name, value, priority)
    }
  }, [open, anchorRef, panelRef, anchorKey, side, fallbackSides, align, gap, margin,
    getAnchorRect, layoutKey, minWidthFromAnchor, frameClearance])
  return position
}
