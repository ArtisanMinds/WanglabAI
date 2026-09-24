/** Draft attachment rail with image thumbnails, compact file cards, and upload progress. */

import { useCallback, useEffect, useLayoutEffect, useRef, useState } from 'react'
import clsx from 'clsx'
import {
  IconChevronLeftOutline14, IconChevronRightOutline14, IconCloseFill14, IconRefreshOutline16,
  LinkIcon, classifyLinkPath, Tooltip,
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

/** One browser-owned image, uploaded file, or active upload in the draft rail. */
export type AttachmentRailItem = AttachmentRailItemLabels & (
  | { kind: 'image'; previewUrl: string }
  | { kind: 'file'; path: string; fileType: string; restoreLabel?: string }
  | {
    kind: 'upload'
    uploadId: string
    phase: 'pending' | 'uploading' | 'done' | 'error'
    percent?: number
    status: string
    retryLabel: string
  }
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
 * Horizontal rail over the caller's draft images, files, and active uploads.
 *
 * The rail scrolls with its scrollbar hidden; overflow is announced by edge
 * arrows recomputed from scroll geometry on scroll, item-count changes, and
 * rail size changes. A vertical wheel pans the rail horizontally. Newly added
 * items are revealed at the end while a remounted draft keeps its start.
 *
 * @param props.items - resolved image thumbnails, file cards, and upload cards.
 * @param props.labels - rail-level strings (group name, open tooltip, arrows).
 * @param props.onOpen - single-click preview of one completed attachment.
 * @param props.onRemove - remove, cancel, or dismiss one item.
 * @param props.onRestoreText - restore a pasted file from its in-card action.
 * @param props.onRetryUpload - retry one failed upload.
 * @param props.locked - whether settled draft attachments are immutable during admission.
 * @returns the rail group with its paging arrows.
 */
export function AttachmentRail<T extends AttachmentRailItem>({
  items, labels, onOpen, onRemove, onRestoreText, onRetryUpload, locked = false,
}: {
  items: readonly T[]
  labels: AttachmentRailLabels
  onOpen: (item: T) => void
  onRemove: (item: T) => void
  onRestoreText?: (item: T) => void
  onRetryUpload?: (item: T) => void
  locked?: boolean
}) {
  const railRef = useRef<HTMLDivElement | null>(null)
  const countRef = useRef<number | null>(null)
  const [edges, setEdges] = useState({ left: false, right: false })
  const updateEdges = useCallback(() => {
    const el = railRef.current
    /* v8 ignore next -- defensive: every caller runs while the rail element is mounted. */
    if (el === null) return
    const left = el.scrollLeft > 1
    const right = el.scrollLeft < el.scrollWidth - el.clientWidth - 1
    setEdges(prev => prev.left === left && prev.right === right ? prev : { left, right })
  }, [])
  useLayoutEffect(() => {
    const grew = countRef.current !== null && items.length > countRef.current
    countRef.current = items.length
    const el = railRef.current
    /* v8 ignore next -- defensive: the rail div renders unconditionally. */
    if (el === null) return
    if (grew) el.scrollLeft = el.scrollWidth - el.clientWidth
    updateEdges()
  }, [items.length, updateEdges])
  useEffect(() => {
    const el = railRef.current
    /* v8 ignore next -- defensive: the rail div renders unconditionally. */
    if (el === null) return
    let disconnect = (): void => {}
    if (typeof ResizeObserver !== 'undefined') {
      const observer = new ResizeObserver(updateEdges)
      observer.observe(el)
      disconnect = () => { observer.disconnect() }
    }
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
    /* v8 ignore next -- defensive: the arrows render only while the rail is mounted. */
    if (el === null) return
    el.scrollBy({ left: direction * Math.max(el.clientWidth - 64, 200), behavior: pageBehavior() })
  }
  return (
    <div className={css.root}>
      {edges.left && (
        <button type="button" className={clsx(css.arrow, css.arrowLeft)}
          aria-label={labels.scrollLeft} onClick={() => { page(-1) }}>
          <IconChevronLeftOutline14 />
        </button>
      )}
      <div ref={railRef} className={css.rail} role="group" aria-label={labels.group} onScroll={updateEdges}>
        {items.map((item) => {
          const pasted = item.kind === 'file' && item.restoreLabel !== undefined && onRestoreText !== undefined
          const percent = item.kind === 'upload' ? item.percent ?? 0 : 0
          return (
            <div key={item.id} className={clsx(css.item, item.kind !== 'image' && css.fileItem)}>
              {item.kind === 'image'
                ? <button type="button" className={css.thumbnail} title={labels.open}
                  aria-label={item.openLabel} data-attachment-kind="image"
                  onClick={() => { onOpen(item) }}>
                  <img src={item.previewUrl} alt={item.alt} />
                </button>
                : item.kind === 'file'
                  ? <div className={clsx(css.fileCard, pasted && css.pastedCard)}
                    data-attachment-kind="file" data-file-type={item.fileType}>
                    <button type="button" className={css.fileOpen} aria-label={item.openLabel}
                      title={pasted ? undefined : item.alt}
                      onClick={() => { onOpen(item) }}>
                      <span className={css.fileIcon}>
                        <LinkIcon kind={classifyLinkPath(item.path)} size={26} />
                      </span>
                      <span className={css.fileText}>
                        <span className={css.fileName}>{item.alt}</span>
                        <span className={css.fileType}>{item.fileType}</span>
                      </span>
                    </button>
                    {pasted && <button type="button" className={css.restoreInline} disabled={locked}
                      onClick={() => { onRestoreText(item) }}>{item.restoreLabel}</button>}
                  </div>
                  : <div className={css.uploadCard} data-upload-phase={item.phase} title={item.alt}
                    role="group" aria-label={item.alt}>
                    <span className={css.fileIcon}>
                      {item.phase === 'error'
                        ? <LinkIcon kind={classifyLinkPath(item.alt)} size={26} />
                        : <span className={css.progress} role="progressbar" aria-label={item.status}
                          aria-valuemin={0} aria-valuemax={100} aria-valuenow={percent} aria-valuetext={`${String(percent)}%`}>
                          <svg viewBox="0 0 36 36" aria-hidden>
                            <circle className={css.track} cx="18" cy="18" r="15" />
                            <circle className={css.fill} cx="18" cy="18" r="15" pathLength="100"
                              strokeDasharray="100" strokeDashoffset={100 - percent} />
                          </svg>
                          <span className={css.percent} aria-hidden>{percent}%</span>
                        </span>}
                    </span>
                    <span className={css.fileText}>
                      <span className={css.fileName}>{item.alt}</span>
                      <span className={css.uploadState} title={item.status}
                        role={item.phase === 'error' ? 'alert' : 'status'}>{item.status}</span>
                    </span>
                    {item.phase === 'error' && onRetryUpload !== undefined && (
                      <Tooltip label={item.retryLabel} side="top">
                        <button type="button" className={css.retry} aria-label={item.retryLabel}
                          onClick={() => { onRetryUpload(item) }}><IconRefreshOutline16 /></button>
                      </Tooltip>
                    )}
                  </div>}
              <button type="button" className={css.remove} aria-label={item.removeLabel}
                disabled={locked && item.kind !== 'upload'} onClick={() => { onRemove(item) }}>
                <IconCloseFill14 size={12} />
              </button>
            </div>
          )
        })}
      </div>
      {edges.right && (
        <button type="button" className={clsx(css.arrow, css.arrowRight)}
          aria-label={labels.scrollRight} onClick={() => { page(1) }}>
          <IconChevronRightOutline14 />
        </button>
      )}
    </div>
  )
}
