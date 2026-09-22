/** Draft attachment rail with image thumbnails, compact file cards, and edge paging. */

import { useCallback, useEffect, useLayoutEffect, useRef, useState } from 'react'
import clsx from 'clsx'
import {
  IconChevronLeftOutline14, IconChevronRightOutline14, IconCloseFill14,
  LinkIcon, classifyLinkPath, HoverCard, Button,
} from '@deepseek-ai/dsh-client-ui-primitives'
import css from './AttachmentRail.module.css'

/** Shared attachment labels; strings arrive resolved by the owner. */
interface AttachmentRailItemLabels {
  /** Stable identity for the React key. */
  id: string
  /** Display name, also used as image alt text. */
  alt: string
  /** Accessible label of the item's remove control. */
  removeLabel: string
  /** Per-file preview label; images use the rail's original-image label. */
  openLabel?: string
}

/** One browser-owned image or uploaded workspace file in the draft rail. */
export type AttachmentRailItem = AttachmentRailItemLabels & (
  | { kind: 'image'; previewUrl: string }
  | { kind: 'file'; path: string; fileType: string; excerpt?: string; restoreLabel?: string }
)

/** Rail-level strings the owner resolves from its own locale namespace. */
export interface AttachmentRailLabels {
  /** Accessible name of the rail group. */
  group: string
  /** Thumbnail tooltip inviting the original-image preview. */
  open: string
  /** Accessible label of the left paging arrow. */
  scrollLeft: string
  /** Accessible label of the right paging arrow. */
  scrollRight: string
}

/** Approximate pixels per wheel step for `deltaMode` LINE deltas (Firefox
 * notch wheels report lines, not pixels). */
const WHEEL_LINE_PX = 16

/** Smooth paging unless the user asked for reduced motion. */
function pageBehavior(): ScrollBehavior {
  // jsdom (the unit lane) implements no matchMedia despite lib.dom's
  // non-optional typing; the optional call keeps that lane on the default.
  // oxlint-disable-next-line typescript/no-unnecessary-condition
  return window.matchMedia?.('(prefers-reduced-motion: reduce)').matches ? 'auto' : 'smooth'
}

/**
 * Horizontal rail over the caller's draft images and uploaded files.
 *
 * The rail scrolls with its scrollbar hidden; overflow is announced by edge
 * arrows recomputed from scroll geometry on scroll, item-count changes, and
 * rail size changes (a ResizeObserver on the rail element, so sidebar or
 * panel resizes count, not only window resizes). A vertical wheel pans the
 * rail horizontally and is consumed exclusively (non-passive listener), a
 * newly added item is revealed at the rail's end while a rail that mounts
 * over an existing draft keeps its start position, and each thumbnail opens
 * on a single click. Image remove controls reveal on hover or focus; file
 * remove controls stay visible. Admission can lock removal while previews
 * remain usable. The owner renders the rail only while items exist.
 *
 * @param props.items - resolved image thumbnails and file cards.
 * @param props.labels - rail-level strings (group name, open tooltip, arrows).
 * @param props.onOpen - single-click preview of one attachment.
 * @param props.onRemove - remove one item from the draft.
 * @param props.onRestoreText - restore a pasted file through its hover-preview action.
 * @param props.locked - whether draft removal is unavailable during admission.
 * @returns the rail group with its paging arrows.
 */
export function AttachmentRail<T extends AttachmentRailItem>({ items, labels, onOpen, onRemove, onRestoreText, locked = false }: {
  items: readonly T[]
  labels: AttachmentRailLabels
  onOpen: (item: T) => void
  onRemove: (item: T) => void
  onRestoreText?: (item: T) => void
  locked?: boolean
}) {
  const railRef = useRef<HTMLDivElement | null>(null)
  // null marks the first layout pass: a rail that MOUNTS over an existing
  // draft (session switch back to held images) is initial display, not
  // growth, and must not jump to the end.
  const countRef = useRef<number | null>(null)
  const [edges, setEdges] = useState({ left: false, right: false })
  const updateEdges = useCallback(() => {
    const el = railRef.current
    /* v8 ignore next -- defensive: every caller runs while the rail element is mounted. */
    if (el === null) return
    // 1px slack: engines report fractional scroll positions at the edges.
    const left = el.scrollLeft > 1
    const right = el.scrollLeft < el.scrollWidth - el.clientWidth - 1
    setEdges(prev => prev.left === left && prev.right === right ? prev : { left, right })
  }, [])
  useLayoutEffect(() => {
    const grew = countRef.current !== null && items.length > countRef.current
    countRef.current = items.length
    const el = railRef.current
    /* v8 ignore next -- defensive: the rail div renders unconditionally, so the layout effect always finds it. */
    if (el === null) return
    // A newly added attachment lands at the rail's end: reveal it.
    if (grew) el.scrollLeft = el.scrollWidth - el.clientWidth
    updateEdges()
  }, [items.length, updateEdges])
  useEffect(() => {
    const el = railRef.current
    /* v8 ignore next -- defensive: the rail div renders unconditionally, so the mount effect always finds it. */
    if (el === null) return
    // The rail's width follows the composer, which resizes with sidebars and
    // panels, not only the window — observe the element itself. jsdom (the
    // unit lane) implements no ResizeObserver; every browser gets the
    // subscription.
    let disconnect = (): void => {}
    if (typeof ResizeObserver !== 'undefined') {
      const observer = new ResizeObserver(updateEdges)
      observer.observe(el)
      disconnect = () => { observer.disconnect() }
    }
    // The rail scrolls horizontally ONLY: any wheel tick with a vertical
    // component is consumed — without preventDefault it would also scroll the
    // conversation behind the composer, and React's root wheel listener is
    // passive, so the exclusion needs this manually attached non-passive
    // listener. A diagonal trackpad pan keeps its horizontal intent; a pure
    // vertical wheel converts to a horizontal step, with LINE and PAGE deltas
    // (Firefox notch wheels) normalized to pixels before the per-tick clamp
    // that keeps a fast wheel followable. A purely horizontal pan stays
    // native.
    const onWheel = (event: globalThis.WheelEvent): void => {
      if (event.deltaY === 0) return
      const scale = event.deltaMode === WheelEvent.DOM_DELTA_LINE
        ? WHEEL_LINE_PX
        : event.deltaMode === WheelEvent.DOM_DELTA_PAGE ? el.clientWidth : 1
      event.preventDefault()
      el.scrollBy({
        left: event.deltaX !== 0
          ? event.deltaX * scale
          : Math.sign(event.deltaY) * Math.min(Math.abs(event.deltaY) * scale, 60),
        behavior: 'auto',
      })
    }
    el.addEventListener('wheel', onWheel, { passive: false })
    return () => {
      disconnect()
      el.removeEventListener('wheel', onWheel)
    }
  }, [updateEdges])
  const page = (direction: -1 | 1): void => {
    const el = railRef.current
    /* v8 ignore next -- defensive: the arrows render only while the rail is mounted, so a click cannot find a null ref. */
    if (el === null) return
    // One viewport minus a card keeps the last visible thumbnail as context;
    // the floor keeps narrow rails paging a useful distance.
    el.scrollBy({ left: direction * Math.max(el.clientWidth - 64, 200), behavior: pageBehavior() })
  }
  return (
    <div className={css.root}>
      {edges.left && (
        <button
          type="button"
          className={clsx(css.arrow, css.arrowLeft)}
          aria-label={labels.scrollLeft}
          onClick={() => { page(-1) }}
        >
          <IconChevronLeftOutline14 />
        </button>
      )}
      <div
        ref={railRef}
        className={css.rail}
        role="group"
        aria-label={labels.group}
        onScroll={updateEdges}
      >
        {items.map((item) => {
          const pasted = item.kind === 'file' && item.restoreLabel !== undefined && onRestoreText !== undefined
          const card = (
            <button
              type="button"
              className={item.kind === 'image' ? css.thumbnail : css.fileCard}
              title={pasted ? undefined : item.kind === 'file' ? item.alt : labels.open}
              aria-label={item.openLabel}
              data-attachment-kind={item.kind}
              data-file-type={item.kind === 'file' ? item.fileType : undefined}
              onClick={() => { if (!pasted) onOpen(item) }}
            >
              {item.kind === 'image'
                ? <img src={item.previewUrl} alt={item.alt} />
                : <>
                  <span className={css.fileIcon}>
                    <LinkIcon kind={classifyLinkPath(item.path)} size={26} />
                  </span>
                  <span className={css.fileText}>
                    <span className={css.fileName}>{item.alt}</span>
                    <span className={css.fileType}>{item.fileType}</span>
                  </span>
                </>}
            </button>
          )
          return (
            <div key={item.id} className={clsx(css.item, item.kind === 'file' && css.fileItem)}>
              {pasted
                ? <HoverCard anchor={card} side="top" openOnClick content={
                  <div className={css.pastePreview}>
                    <button type="button" className={css.previewTitle} aria-label={item.openLabel}
                      onClick={() => { onOpen(item) }}>{item.alt}</button>
                    <span className={css.previewType}>{item.fileType}</span>
                    {item.excerpt !== undefined && <div className={css.excerpt}>{item.excerpt}</div>}
                    <Button className={css.restore} variant="outline" size="sm" disabled={locked}
                      onClick={() => { onRestoreText(item) }}>{item.restoreLabel}</Button>
                  </div>
                } />
                : card}
              <button
                type="button"
                className={css.remove}
                aria-label={item.removeLabel}
                disabled={locked}
                onClick={() => { onRemove(item) }}
              >
                <IconCloseFill14 size={12} />
              </button>
            </div>
          )
        })}
      </div>
      {edges.right && (
        <button
          type="button"
          className={clsx(css.arrow, css.arrowRight)}
          aria-label={labels.scrollRight}
          onClick={() => { page(1) }}
        >
          <IconChevronRightOutline14 />
        </button>
      )}
    </div>
  )
}
