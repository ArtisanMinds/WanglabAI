// Adapted from dsh-message-rail, Copyright (c) 2026 wx-yss.
// MIT license: ../../../LICENSE.message-rail

import { memo, useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState } from 'react'
import type { CSSProperties, RefObject } from 'react'
import type { ChatSnapshot } from '@deepseek-ai/dsh-client-runtime/client'
import type { AssistantChatData, ChatNode } from '../contract/chat-nodes.ts'
import type { ChatViewSlotProps } from '../contract/slots.ts'
import { assistantText } from './turn-assistant.ts'
import css from './MessageRail.module.css'

const MAX_TICKS = 50
const TICK_HEIGHT = 11
const EDGE_GAP = 8

interface RailProps {
  nodeKeys: readonly string[]
  listRef: RefObject<HTMLDivElement | null>
  columnRef: RefObject<HTMLDivElement | null>
  useSession: ChatViewSlotProps['useSession']
  hasMore: boolean
  loadingOlder: boolean
  loadOlder: () => void
  jumpTo: (key: string) => void
  t: ChatViewSlotProps['t']
}

interface RailRect {
  left: number
  top: number
  height: number
  width: number
  bottom: number
  viewportTop: number
  right: number
  step: number
}

function excerpt(text: string, length: number): string {
  const compact = text.replace(/\s+/g, ' ').trim()
  return compact.length > length ? `${compact.slice(0, length)}...` : compact
}

function previewText(node: ChatNode<'user' | 'steering'>, t: RailProps['t']): string {
  return excerpt(node.data.content
    .map(block => block.type === 'text' ? block.text : block.type === 'image' ? t('image.label') : '')
    .join(' '), 56)
}

function lastReply(chat: ChatSnapshot, node: ChatNode<'user' | 'steering'> | undefined): AssistantChatData | undefined {
  if (node === undefined || !('turn' in node.location)) return undefined
  const keys = chat.locations.getTurn(node.location.turn.turn)
  for (let index = keys.length - 1; index >= 0; index--) {
    const candidate = chat.nodes.get(keys[index]!) as ChatNode | undefined
    if (candidate === undefined || candidate.anchorSeq < node.anchorSeq) continue
    if (candidate.kind === 'turn-tail' && candidate.data.closing !== null) return candidate.data.closing
    if (candidate.kind === 'assistant-step' && candidate.data.blocks.some(block => block.kind === 'text')) return candidate.data
  }
  return undefined
}

const RailTick = memo(function RailTick({ nodeKey, index, step, distance, current, useSession, jumpTo, hover, t }: {
  nodeKey: string
  index: number
  step: number
  distance: number
  current: boolean
  useSession: RailProps['useSession']
  jumpTo: RailProps['jumpTo']
  hover: (key: string | null) => void
  t: RailProps['t']
}) {
  const node = useSession(snapshot => snapshot.chat.nodes.get(nodeKey)) as ChatNode<'user' | 'steering'> | undefined
  const hasReply = useSession(snapshot => lastReply(snapshot.chat, node) !== undefined)
  if (node === undefined) return null
  return <button
    type="button"
    className={css.tick}
    data-rail-key={nodeKey}
    data-pending={hasReply ? undefined : ''}
    aria-label={`${t('chat.messageRail.jump')}: ${previewText(node, t)}`}
    aria-current={current ? 'location' : undefined}
    style={{ top: index * step, '--tick-width': `${6.5 * Math.max(1, 5 - distance)}px` } as CSSProperties}
    onPointerEnter={() => hover(nodeKey)}
    onFocus={() => hover(nodeKey)}
    onBlur={() => hover(null)}
    onClick={() => jumpTo(nodeKey)}
  ><span aria-hidden /></button>
})

function MessagePreview({ nodeKey, useSession, rect, anchorY, t }: {
  nodeKey: string
  useSession: RailProps['useSession']
  rect: RailRect
  anchorY: number
  t: RailProps['t']
}) {
  const previewRef = useRef<HTMLDivElement | null>(null)
  const node = useSession(snapshot => snapshot.chat.nodes.get(nodeKey)) as ChatNode<'user' | 'steering'> | undefined
  const reply = useSession(snapshot => lastReply(snapshot.chat, node))
  const left = rect.left + rect.width + EDGE_GAP
  useLayoutEffect(() => {
    const preview = previewRef.current
    if (preview === null) return
    const fit = () => {
      const height = preview.getBoundingClientRect().height
      preview.style.top = `${Math.max(rect.viewportTop + EDGE_GAP,
        Math.min(anchorY - height / 2, rect.bottom - EDGE_GAP - height))}px`
    }
    fit()
    const observer = new ResizeObserver(fit)
    observer.observe(preview)
    return () => observer.disconnect()
  }, [anchorY, rect])
  if (node === undefined) return null
  return <div ref={previewRef} className={css.preview} role="tooltip" style={{
    left, maxWidth: Math.min(240, rect.right - left - EDGE_GAP),
    maxHeight: rect.bottom - rect.viewportTop - 2 * EDGE_GAP,
  }}>
    <div className={css.previewTitle}>{previewText(node, t)}</div>
    <p>{reply === undefined ? t('chat.activity.waiting') : excerpt(assistantText(reply.blocks), 126)}</p>
  </div>
}

/** Sample loaded turns and page earlier history when the reader scrolls to its start. */
export const MessageRail = memo(function MessageRail({
  nodeKeys, listRef, columnRef, useSession, hasMore, loadingOlder, loadOlder, jumpTo, t,
}: RailProps) {
  const rowsRef = useRef(new Map<string, HTMLElement>())
  const [rect, setRect] = useState<RailRect | null>(null)
  const [activeKey, setActiveKey] = useState<string | null>(nodeKeys.at(-1) ?? null)
  const [hoveredKey, setHoveredKey] = useState<string | null>(null)
  const dragging = useRef(false)
  const dragKey = useRef<string | null>(null)
  const highlightedRef = useRef<HTMLElement | null>(null)
  const highlightTimer = useRef<ReturnType<typeof setTimeout> | null>(null)
  const sampled = useMemo(() => {
    if (nodeKeys.length <= MAX_TICKS) return nodeKeys
    const indexes = Array.from({ length: MAX_TICKS }, (_, index) => Math.round(index * (nodeKeys.length - 1) / (MAX_TICKS - 1)))
    const active = activeKey === null ? -1 : nodeKeys.indexOf(activeKey)
    if (active > 0 && active < nodeKeys.length - 1 && !indexes.includes(active)) {
      const slot = Math.min(MAX_TICKS - 2, Math.max(1, Math.round(active * (MAX_TICKS - 1) / (nodeKeys.length - 1))))
      indexes[slot] = active
      indexes.sort((left, right) => left - right)
    }
    return indexes.map(index => nodeKeys[index]!)
  }, [nodeKeys, activeKey])

  useEffect(() => {
    const list = listRef.current
    if (list === null || !hasMore || loadingOlder) return
    const viewport = list.closest<HTMLElement>('[data-conversation-scroll]') ?? list
    let previousTop = viewport.scrollTop
    let frame = 0
    let requested = false
    const page = () => {
      if (frame !== 0 || requested) return
      frame = requestAnimationFrame(() => { frame = 0; requested = true; loadOlder() })
    }
    const scroll = () => {
      const top = viewport.scrollTop
      if (!document.documentElement.hasAttribute('data-sidebar-resizing') && top < previousTop && top <= 128) page()
      previousTop = top
    }
    const wheel = (event: WheelEvent) => {
      if (event.deltaY < 0 && viewport.scrollTop <= 128) page()
    }
    viewport.addEventListener('scroll', scroll, { passive: true })
    viewport.addEventListener('wheel', wheel, { passive: true })
    return () => {
      viewport.removeEventListener('scroll', scroll)
      viewport.removeEventListener('wheel', wheel)
      cancelAnimationFrame(frame)
    }
  }, [hasMore, loadingOlder, loadOlder, listRef])

  useEffect(() => {
    const list = listRef.current
    const column = columnRef.current
    if (list === null || column === null) return
    const scrollport = list.closest<HTMLElement>('[data-conversation-scroll]') ?? list
    const composer = scrollport.querySelector<HTMLElement>('[data-composer-seat]')
    const keySet = new Set(nodeKeys)
    const rowOwners = new Map<HTMLElement, { key: string; index: number }>()
    const inBand = new Set<HTMLElement>()
    let readingObserver: IntersectionObserver | null = null
    let readingHeight = -1
    let frame = 0
    const root = document.documentElement
    let paused = root.hasAttribute('data-sidebar-resizing')

    const observeRows = () => {
      if (paused) return
      const rows = new Map<string, HTMLElement>()
      let owner: string | undefined
      for (const [index, row] of [...column.querySelectorAll<HTMLElement>('[data-chat-anchor-key]')].entries()) {
        const key = row.dataset.chatAnchorKey!
        if (keySet.has(key)) { owner = key; rows.set(key, row) }
        if (owner !== undefined) {
          rowOwners.set(row, { key: owner, index })
          readingObserver?.observe(row)
        }
      }
      for (const row of rowOwners.keys()) {
        if (row.isConnected) continue
        readingObserver?.unobserve(row)
        rowOwners.delete(row)
        inBand.delete(row)
      }
      rowsRef.current = rows
    }
    const measure = () => {
      frame = 0
      if (paused) return
      const viewport = scrollport.getBoundingClientRect()
      const content = column.getBoundingClientRect()
      const viewportTop = Math.max(0, viewport.top)
      const bottom = Math.min(window.innerHeight, viewport.bottom, composer?.getBoundingClientRect().top ?? viewport.bottom)
      const available = bottom - viewportTop
      const mobile = window.innerWidth < 768
      const inset = mobile ? 4 : 12
      const step = Math.max(0, available - (mobile ? 32 : 48)) * 0.6 / (MAX_TICKS - 1)
      const height = (Math.min(nodeKeys.length, MAX_TICKS) - 1) * step + TICK_HEIGHT
      const width = Math.min(mobile ? 24 : 36, content.left - viewport.left - inset - 4)
      if (width <= 0 || step <= 0) { setRect(null); return }
      const next = {
        left: viewport.left + inset,
        top: viewportTop + (available - height) / 2,
        height, width, bottom, viewportTop, right: Math.min(window.innerWidth, viewport.right), step,
      }
      setRect(current => current !== null && Object.keys(next).every(key =>
        current[key as keyof RailRect] === next[key as keyof RailRect]) ? current : next)
      if (readingHeight === available || typeof IntersectionObserver === 'undefined') return
      readingHeight = available
      readingObserver?.disconnect()
      inBand.clear()
      const line = Math.min(160, available * 0.28)
      readingObserver = new IntersectionObserver(entries => {
        if (paused) return
        for (const entry of entries) {
          const row = entry.target as HTMLElement
          if (entry.isIntersecting) inBand.add(row)
          else inBand.delete(row)
        }
        let first: { key: string; index: number } | undefined
        for (const row of inBand) {
          const owner = rowOwners.get(row)
          if (owner !== undefined && (first === undefined || owner.index < first.index)) first = owner
        }
        if (first !== undefined) setActiveKey(first.key)
      }, { root: scrollport, rootMargin: `-${Math.round(line)}px 0px -${Math.max(0, Math.round(viewport.height - line - 16))}px 0px`, threshold: 0 })
      observeRows()
    }
    const schedule = () => { if (!paused && frame === 0) frame = requestAnimationFrame(measure) }
    window.addEventListener('resize', schedule)
    const observer = new ResizeObserver(schedule)
    const mutations = new MutationObserver(observeRows)
    const observeLayout = () => {
      observer.observe(scrollport)
      observer.observe(column)
      if (composer !== null) observer.observe(composer)
      mutations.observe(column, { childList: true })
    }
    const resizeState = new MutationObserver(() => {
      const next = root.hasAttribute('data-sidebar-resizing')
      if (next === paused) return
      paused = next
      if (paused) {
        cancelAnimationFrame(frame)
        frame = 0
        observer.disconnect()
        mutations.disconnect()
        readingObserver?.disconnect()
        setHoveredKey(null)
      } else {
        readingHeight = -1
        observeLayout()
        schedule()
      }
    })
    resizeState.observe(root, { attributes: true, attributeFilter: ['data-sidebar-resizing'] })
    if (!paused) { observeRows(); measure(); observeLayout() }
    return () => {
      window.removeEventListener('resize', schedule)
      observer.disconnect()
      readingObserver?.disconnect()
      mutations.disconnect()
      resizeState.disconnect()
      cancelAnimationFrame(frame)
    }
  }, [nodeKeys, listRef, columnRef])

  const clearHighlight = useCallback(() => {
    highlightedRef.current?.removeAttribute('data-message-rail-focus')
    highlightedRef.current = null
    if (highlightTimer.current !== null) clearTimeout(highlightTimer.current)
    highlightTimer.current = null
  }, [])
  useEffect(() => clearHighlight, [clearHighlight])
  const jump = useCallback((key: string) => {
    clearHighlight()
    jumpTo(key)
    setActiveKey(key)
    const row = rowsRef.current.get(key)
    if (row === undefined) return
    row.setAttribute('data-message-rail-focus', '')
    highlightedRef.current = row
    highlightTimer.current = setTimeout(clearHighlight, 900)
  }, [jumpTo, clearHighlight])

  if (rect === null) return null
  const hoverIndex = hoveredKey === null ? -1 : sampled.indexOf(hoveredKey)
  const pointTo = (clientY: number) => {
    const index = rect.step > 0 ? Math.round((clientY - rect.top - TICK_HEIGHT / 2) / rect.step) : 0
    const key = sampled[Math.min(sampled.length - 1, Math.max(0, index))]
    if (key === undefined) return
    setHoveredKey(key)
    if (dragging.current && dragKey.current !== key) { dragKey.current = key; jump(key) }
  }
  return <nav className={css.rail} aria-label={t('chat.messageRail')} aria-busy={loadingOlder}
    style={{ left: rect.left, top: rect.top, height: rect.height, width: rect.width }}>
    <div className={css.track} style={{ height: rect.height }}
      onPointerDown={event => {
        if (event.button !== 0 || event.pointerType === 'touch') return
        dragging.current = true
        dragKey.current = null
        event.currentTarget.setPointerCapture(event.pointerId)
        pointTo(event.clientY)
      }}
      onPointerMove={event => { if (event.pointerType !== 'touch') pointTo(event.clientY) }}
      onPointerUp={event => {
        dragging.current = false
        if (event.currentTarget.hasPointerCapture(event.pointerId)) event.currentTarget.releasePointerCapture(event.pointerId)
      }}
      onPointerCancel={() => { dragging.current = false; setHoveredKey(null) }}
      onPointerLeave={() => { if (!dragging.current) setHoveredKey(null) }}>
      {sampled.map((nodeKey, index) => <RailTick
        key={nodeKey} nodeKey={nodeKey} index={index} step={rect.step}
        current={nodeKey === (hoveredKey ?? activeKey)} distance={hoverIndex < 0 ? Infinity : Math.abs(index - hoverIndex)}
        useSession={useSession} jumpTo={jump} hover={setHoveredKey} t={t}
      />)}
    </div>
    {hoveredKey !== null && hoverIndex >= 0 && <MessagePreview
      nodeKey={hoveredKey} useSession={useSession} rect={rect}
      anchorY={rect.top + hoverIndex * rect.step + TICK_HEIGHT / 2} t={t}
    />}
  </nav>
})
