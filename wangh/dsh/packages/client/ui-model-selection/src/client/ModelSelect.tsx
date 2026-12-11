/**
 * ModelSelect: the composer's named model seat (`conversation.input.model`).
 * Two-level selection per figma 496:26454's MenuDropdown: the root menu is
 * the Model / Effort row pair (label + current value + a right chevron),
 * each drilling into its own list — the provider-grouped model list over
 * the shared directory, and the effort levels. The trigger (313:14108's
 * ToggleButton) shows both: model name + effort in the caption tone.
 * Model catalogs above four entries show search, which retains focus while
 * ↑/↓ cycle the highlighted result; Enter and Tab accept it. Smaller model
 * catalogs, root panes, and effort panes move focus between rows. Escape and Shift+Tab leave a drilled pane first and otherwise close
 * back to the trigger. A drilled pane focuses the current effort or model
 * search field. Provider headings paint their background only while pinned
 * by scrolling. Clearing a query restores the full list and search focus.
 * Selecting restores trigger focus without a ring until the trigger loses focus
 * or the menu reopens. Mobile devices restore button focus when opening or
 * drilling; model search takes focus only after explicit user input.
 * Model names match a case-insensitive ordered subsequence
 * within each provider group, ranked by
 * prefix, alignment score, then catalog order. Returning to the root pane
 * hands focus back to the cell that opened it. Data and submission ride the
 * same per-session ModelDirectory as the /model popup; exact-model reasoning
 * metadata and the selected effort come from the Host rather than a
 * client-owned vocabulary. A rejected selection announces through the shared
 * transient Toast anchored to the composer card; the in-menu strip with
 * Retry remains the catalog-load surface. While the directory's pending
 * selection is unsettled, the trigger shows a spinner in place of its
 * chevron, and each row whose value that selection carries shows one in place
 * of its check mark.
 */
import { MenuGroup, MenuSurface, observeStickyMenuGroups } from '@deepseek-ai/dsh-client-ui-primitives/client'
import {
  useCallback, useEffect, useId, useLayoutEffect, useMemo, useRef, useState, useSyncExternalStore,
  type ChangeEvent, type CSSProperties, type KeyboardEvent, type FocusEvent,
} from 'react'
import clsx from 'clsx'
import type { ModelSelection } from '@deepseek-ai/dsh-api-remotes/client'
import type { ModelProviderGroup, ModelReasoningEffort } from '@deepseek-ai/dsh-api-settings-controller/types'
import {
  IconCheckOutlineRegular, IconChevronDownOutlineRegular, IconChevronRightOutlineRegular, IconCloseFillRegular,
  IconDataOutlineRegular, IconWarningOutlineRegular, IconAgentPresetOutlineRegular, IconSettingsOutlineRegular, IconImageOutlineRegular, HoverCard, Tooltip, Input, StateDot, Tag, Toast,
} from '@deepseek-ai/dsh-client-ui-primitives/client'
import type { PropsLocale, PropsRenderSlots, PropsRuntime } from '@deepseek-ai/dsh-client-ui-slots/client'
// Type-only: the `useMobile` standard prop merge.
import type {} from '@deepseek-ai/dsh-client-ui-responsive/client'
import type { ModelLabelOwner, ModelMenuControls, ModelMenuPaneRef, ModelSelectInjected } from './slots.ts'
import css from './ModelSelect.module.css'
import { TextSearchIndex } from '@deepseek-ai/dsh-util-text-search'
import { orderModelProviders } from './provider-order.ts'

/** Which pane the dropdown shows: the root menu, one drilled-in list, or a plugin-owned detail pane. */
type Pane =
  | { kind: 'root' }
  | { kind: 'model' }
  | { kind: 'effort' }
  | { kind: 'resolution' | 'aspectRatio' }
  | { kind: 'detail'; pane: ModelMenuPaneRef }

/** Any pane reached by drilling from the root menu. */
type DrilledPane = Exclude<Pane, { kind: 'root' }>

const ROOT_PANE: Pane = { kind: 'root' }
const MODEL_PANE: DrilledPane = { kind: 'model' }
const EFFORT_PANE: DrilledPane = { kind: 'effort' }

// DeepSeek's own routes accept `off` in requests, but conversations with thinking
// disabled give poor results, so the seat offers it only as the model's default.
const OFF_HIDDEN_PROVIDERS: ReadonlySet<string> = new Set(['deepseek-account', 'deepseek-official'])

/** One dynamic effort row; undefined means preserve the provider default. */
interface EffortChoice {
  key: string
  effort: string | undefined
  label: string
}

/** Unplaced portal card: hidden but laid out at a fixed origin so offsetWidth/offsetHeight are real (Menu primitive's measure pass). */
interface ModelChoice {
  group: ModelProviderGroup
  model: ModelProviderGroup['models'][number]
  selection: ModelSelection
}

interface DisplayGroup {
  key: string
  label: string
  choices: ModelChoice[]
}

function initialReasoningEffort(model: ModelProviderGroup['models'][number]): string | undefined {
  if (model.isImageModel === true) return undefined
  const efforts = model.reasoning?.efforts
  if (model.preferredReasoningEffort !== undefined
    && efforts !== undefined
    && efforts.some(item => item.id === model.preferredReasoningEffort)) {
    return model.preferredReasoningEffort
  }
  const fallback = model.reasoning?.defaultEffort
  return fallback !== undefined && efforts?.some(item => item.id === fallback)
    ? fallback
    : undefined
}

/**
 * Administrator tags are user-authored display data.  Normalize the small
 * amount of formatting variance that commonly appears in those tags so
 * `Claude`, ` Claude `, and full-width/duplicated whitespace become one
 * visible group while the first spelling remains the label users recognize.
 */
function displayGroupLabel(value: unknown, fallback: string): { key: string; label: string } {
  const label = (typeof value === 'string' ? value : '')
    .normalize('NFKC')
    .replace(/\s+/gu, ' ')
    .trim()
  const resolved = label || fallback.trim() || 'Other'
  return { key: resolved.toLocaleLowerCase(), label: resolved }
}

function CatalogIcon({ src, className }: {
  src?: string | undefined
  className: string | undefined
}) {
  const [failed, setFailed] = useState(false)
  useEffect(() => { setFailed(false) }, [src])
  return (
    <span className={className} aria-hidden="true">
      {(src === undefined || failed) && <IconAgentPresetOutlineRegular size={14} />}
      {src !== undefined && !failed && (
        <img
          src={src}
          alt=""
          loading="lazy"
          fetchPriority="auto"
          decoding="async"
          referrerPolicy="no-referrer"
          onError={() => { setFailed(true) }}
        />
      )}
    </span>
  )
}

/*
 * Lucide ArrowRight and Type artwork, v0.468.0.
 *
 * ISC License
 *
 * Copyright (c) for portions of Lucide are held by Cole Bemis 2013-2022 as part of Feather (MIT). All other copyright (c) for Lucide are held by Lucide Contributors 2022.
 *
 * Permission to use, copy, modify, and/or distribute this software for any
 * purpose with or without fee is hereby granted, provided that the above
 * copyright notice and this permission notice appear in all copies.
 *
 * THE SOFTWARE IS PROVIDED "AS IS" AND THE AUTHOR DISCLAIMS ALL WARRANTIES
 * WITH REGARD TO THIS SOFTWARE INCLUDING ALL IMPLIED WARRANTIES OF
 * MERCHANTABILITY AND FITNESS. IN NO EVENT SHALL THE AUTHOR BE LIABLE FOR
 * ANY SPECIAL, DIRECT, INDIRECT, OR CONSEQUENTIAL DAMAGES OR ANY DAMAGES
 * WHATSOEVER RESULTING FROM LOSS OF USE, DATA OR PROFITS, WHETHER IN AN
 * ACTION OF CONTRACT, NEGLIGENCE OR OTHER TORTIOUS ACTION, ARISING OUT OF
 * OR IN CONNECTION WITH THE USE OR PERFORMANCE OF THIS SOFTWARE.
 */
function ModalityGlyph({ kind }: { kind: 'type' | 'arrow-right' }) {
  const size = kind === 'type' ? 14 : 12
  return (
    <svg width={size} height={size} viewBox="0 0 24 24" fill="none" stroke="currentColor"
      strokeWidth={1.5} strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
      {kind === 'type' ? <>
        <polyline points="4 7 4 4 20 4 20 7" />
        <line x1="9" x2="15" y1="20" y2="20" />
        <line x1="12" x2="12" y1="4" y2="20" />
      </> : <>
        <path d="M5 12h14" />
        <path d="m12 5 7 7-7 7" />
      </>}
    </svg>
  )
}

function ModelModalities({ model, t }: {
  model: ModelChoice['model']
} & PropsLocale<'model'>) {
  const groups = [
    { direction: 'input', active: model.inputModalities ?? [] },
    { direction: 'output', active: model.outputModalities ?? [] },
  ] as const
  return (
    <span className={css.modalities}>
      {groups.map(({ direction, active }) => (
        <span className={css.modalityDirection} key={direction} aria-label={t(`modality.${direction}`)}>
          {direction === 'output' && <ModalityGlyph kind="arrow-right" />}
          {(['text', 'image'] as const).map(modality => {
            const enabled = active.some(value => value === modality)
            const label = `${t(`modality.${direction}`)}: ${t(`modality.${modality}`)}${enabled ? '' : ` (${t('modality.unsupported')})`}`
            return (
              <span key={modality} role="img" aria-label={label} title={label}
                className={clsx(css.modalityIcon, enabled && css.modalityEnabled)}>
                {modality === 'text' ? <ModalityGlyph kind="type" /> : <IconImageOutlineRegular size={14} />}
              </span>
            )
          })}
        </span>
      ))}
    </span>
  )
}

function ImageCapabilities({ model, t }: {
  model: ModelChoice['model']
} & PropsLocale<'model'>) {
  const capabilities: string[] = []
  if (model.isImageModel === true && model.imageGeneration?.resolutions.some(value => value === '2K' || value === '4K')) {
    capabilities.push(t('image.highDefinition'))
  }
  if (model.isImageModel === true && (model.imageGeneration?.aspectRatios.length ?? 0) > 1) {
    capabilities.push(t('image.adjustable'))
  }
  if (capabilities.length === 0) return null
  return (
    <span className={css.capabilities} aria-label={capabilities.join(' | ')}>{capabilities.join(' | ')}</span>
  )
}

function ModelPrice({ model, t }: {
  model: ModelChoice['model']
} & PropsLocale<'model'>) {
  const { price } = model
  if (price === undefined || price.mode === 'unavailable') {
    return <div className={css.previewPrice}>{t('price.unavailable')}</div>
  }
  const input = price.mode === 'request' ? 0 : price.input
  const output = price.mode === 'request' ? price.request : price.output
  return (
    <div className={css.previewPrice}>
      {(model.isImageModel !== true || input !== 0) && <span>{t('price.input')} {input}</span>}
      <span>{t('price.output')} {output}</span>
      <span className={css.priceUnit}>{t(price.mode === 'request' ? 'price.request' : 'price.tokens')}</span>
    </div>
  )
}


/**
 * Render the composer model seat.
 * @param props - owner share (locked) + injected face (shared directory
 * store/verbs) + the standard locale seat.
 * @returns the trigger and, while open, the two-level menu.
 */
export function ModelSelect(
  { locked, available, directory, load, select, resolveText, t, renderSlot, useMobile, useDocumentPortal }:
  ModelSelectInjected & Pick<PropsRuntime<'conversation.input.model'>, 'locked' | 'useMobile' | 'useDocumentPortal'> & PropsLocale<'model'>
    & Omit<PropsRenderSlots<'conversation.input.model.label' | 'conversation.input.model.options' | 'conversation.input.model.pane'>, 'SessionProvider'>,
) {
  const state = useSyncExternalStore(
    fn => directory.subscribe(fn),
    () => directory.getSnapshot(),
  )
  const mobile = useMobile()
  const Portal = useDocumentPortal()
  const [open, setOpen] = useState(false)
  const [pane, setPane] = useState<Pane>(ROOT_PANE)
  const [query, setQuery] = useState('')
  const [highlightedIndex, setHighlightedIndex] = useState<number | null>(null)
  const [selectionFocus, setSelectionFocus] = useState(false)
  // The in-menu error strip serves catalog loads (its Retry re-runs the
  // load); a rejected SELECTION announces through the transient toast
  // instead, so the strip renders only while the latest failure-capable
  // action was a load.
  const lastActionRef = useRef<'load' | 'select'>('load')
  const [toast, setToast] = useState<{ seq: number; text: string } | null>(null)
  const toastSeq = useRef(0)
  const rootRef = useRef<HTMLDivElement | null>(null)
  const triggerRef = useRef<HTMLButtonElement | null>(null)
  const searchRef = useRef<HTMLInputElement | null>(null)
  const menuRef = useRef<HTMLDivElement | null>(null)
  const groupsRef = useRef<HTMLDivElement | null>(null)
  const itemRefs = useRef<(HTMLButtonElement | null)[]>([])
  const id = useId()
  const anchorStyle: CSSProperties & Record<'--dsh-model-anchor', string> = {
    '--dsh-model-anchor': `--dsh-model-${id.replace(/[^\w-]/g, '')}`,
  }

  const displayGroups = useMemo<readonly DisplayGroup[]>(() => {
    const byLabel = new Map<string, DisplayGroup>()
    const seenModels = new Set<string>()
    for (const group of orderModelProviders(state.groups)) {
      for (const model of group.models) {
        const modelKey = `${group.id}:${model.id}`
        // A provider may expose the same model through a native and an alias
        // route.  It is still one OpenWebUI-managed choice; rendering it twice
        // makes the tag look like a repeated heading and makes selection
        // appear to change when it has not.
        if (seenModels.has(modelKey)) continue
        seenModels.add(modelKey)
        const { key, label } = displayGroupLabel(
          model.groupLabel ?? group.label ?? (group.id === 'deepseek-account' ? t('provider.account') : group.name),
          group.name,
        )
        let display = byLabel.get(key)
        if (display === undefined) {
          display = { key, label, choices: [] }
          byLabel.set(key, display)
        }
        const reasoningEffort = initialReasoningEffort(model)
        display.choices.push({
          group,
          model,
          selection: {
            provider: group.id,
            model: model.id,
            ...reasoningEffort === undefined
              ? {}
              : { reasoningEffort },
          },
        })
      }
    }
    const order = new Map((state.modelOrder ?? []).map((id, index) => [id, index]))
    for (const group of byLabel.values()) {
      group.choices.sort((a, b) => (order.get(a.model.id) ?? order.size) - (order.get(b.model.id) ?? order.size))
    }
    const pinned = (state.pinnedModels ?? []).flatMap(id => [...byLabel.values()].flatMap(group => group.choices.filter(choice => choice.model.id === id)))
    return [
      ...(pinned.length ? [{ key: 'personal:pinned', label: t('menu.pinned'), choices: pinned }] : []),
      ...byLabel.values(),
    ]
  }, [state.groups, state.modelOrder, state.pinnedModels, t])
  const choices = useMemo(
    () => displayGroups.flatMap(group => group.choices),
    [displayGroups],
  )
  const showSearch = choices.length > 4
  const groupIndexes = useMemo(() => displayGroups.map(group => ({
    group, index: new TextSearchIndex(group.choices, choice => ({ fuzzy: [choice.model.name, choice.model.id], substring: [choice.model.description] })),
  })), [displayGroups])
  const filteredGroups = useMemo(() => groupIndexes.map(({ group, index }) => ({
    ...group, choices: index.search(showSearch ? query : ''),
  })).filter(group => group.choices.length > 0), [groupIndexes, query, showSearch])
  const visibleModels = useMemo(() => filteredGroups.flatMap(group => group.choices.map(choice => choice.selection)), [filteredGroups])
  const currentVisibleIndex = visibleModels.findIndex(model =>
    model.provider === state.current?.provider && model.model === state.current.model)
  const activeModelIndex = Math.min(highlightedIndex ?? Math.max(0, currentVisibleIndex), visibleModels.length - 1)
  const selectedIndex = state.current === null
    ? -1
    : choices.findIndex(c => c.selection.provider === state.current?.provider && c.selection.model === state.current.model)
  const currentChoice = choices[selectedIndex]
  const imageGeneration = currentChoice?.model.imageGeneration
  const imageControls = useMemo<readonly ('resolution' | 'aspectRatio')[]>(() => currentChoice?.model.isImageModel === true ? ['resolution', 'aspectRatio'] : [], [currentChoice?.model.isImageModel])
  const imageOptions = {
    resolution: imageGeneration?.resolutions.includes(state.current?.imageGeneration?.resolution ?? '1K')
      ? state.current?.imageGeneration?.resolution ?? '1K' : imageGeneration?.resolutions[0] ?? '1K',
    aspectRatio: imageGeneration?.aspectRatios.includes(state.current?.imageGeneration?.aspectRatio ?? 'auto')
      ? state.current?.imageGeneration?.aspectRatio ?? 'auto' : 'auto',
  }
  const reasoning = currentChoice?.model.isImageModel === true ? undefined : currentChoice?.model.reasoning
  const effectiveEffort = state.current?.reasoningEffort ?? reasoning?.defaultEffort
  const effortLabel = currentChoice?.model.isImageModel === true
    ? undefined
    : reasoning === undefined
      ? state.retainedEffort
      : effectiveEffort === undefined
        ? t('effort.providerDefault')
        : reasoning.efforts.find(level => level.id === effectiveEffort)?.name ?? effectiveEffort
  const hidesOff = currentChoice !== undefined && OFF_HIDDEN_PROVIDERS.has(currentChoice.selection.provider)
  const effortChoices = useMemo<readonly EffortChoice[]>(() => {
    if (reasoning === undefined) return []
    const offered = hidesOff
      ? reasoning.efforts.filter(effort => effort.id !== 'off' || effort.id === reasoning.defaultEffort)
      : reasoning.efforts
    return [
      ...reasoning.defaultEffort === undefined
        ? [{ key: 'provider-default', effort: undefined, label: t('effort.providerDefault') }]
        : [],
      ...offered.map((effort: ModelReasoningEffort) => ({
        key: `effort:${effort.id}`,
        effort: effort.id,
        label: effort.name,
      })),
    ]
  }, [reasoning, hidesOff, t])
  const { pending } = state
  const busy = pending !== null

  const reload = (force = false): void => {
    lastActionRef.current = 'load'
    load(force)
  }

  useEffect(() => {
    if (!open) return
    const closeOutside = (event: MouseEvent): void => {
      // The portaled card is outside the trigger subtree; check both.
      if (rootRef.current?.contains(event.target as Node) === true) return
      if (menuRef.current?.contains(event.target as Node) === true) return
      setOpen(false)
    }
    // WebKit touch taps on non-clickable areas dispatch pointerdown without mousedown.
    document.addEventListener('pointerdown', closeOutside)
    document.addEventListener('mousedown', closeOutside)
    return () => {
      document.removeEventListener('pointerdown', closeOutside)
      document.removeEventListener('mousedown', closeOutside)
    }
  }, [open])

  useLayoutEffect(() => {
    if (!showSearch) {
      setQuery('')
      setHighlightedIndex(null)
    }
  }, [showSearch])

  // Pane switches unmount the focused row; restore focus inside the menu so
  // keyboard navigation remains available.
  const paneFocus = useRef<'drill' | DrilledPane | null>(null)
  const previousShowSearch = useRef(showSearch)
  useEffect(() => {
    const changedSearchMode = previousShowSearch.current !== showSearch
    previousShowSearch.current = showSearch
    const intent = paneFocus.current ?? (changedSearchMode && pane.kind === 'model' ? 'drill' : null)
    paneFocus.current = null
    if (!open || intent === null) return
    if (intent === 'drill') {
      if (pane.kind === 'detail') {
        // A detail pane places its own initial focus (autoFocus commits before
        // this effect); otherwise the surface keeps the menu's keys reachable.
        if (menuRef.current?.contains(document.activeElement) !== true) (menuRef.current ?? triggerRef.current)?.focus()
        return
      }
      if (pane.kind === 'model' && showSearch && !mobile) {
        searchRef.current?.focus()
        return
      }
      // The checked row is the value in use; a pane without one opens on its
      // first row.
      const checked = menuRef.current?.querySelector<HTMLElement>('[role="menuitemradio"][aria-checked="true"]:not([disabled])')
      const target = checked ?? itemRefs.current.find(item => item !== null && !item.disabled)
      // Rows a selection in flight disabled cannot take the keyboard; the
      // trigger does, so the card's keys still reach the menu.
      ;(target ?? triggerRef.current)?.focus()
      return
    }
    const cell = intent.kind === 'resolution' || intent.kind === 'aspectRatio'
      ? itemRefs.current[1 + imageControls.indexOf(intent.kind)]
      : intent.kind === 'detail'
      ? Array.from(menuRef.current?.querySelectorAll<HTMLButtonElement>('[data-model-menu-pane]') ?? [])
        .find(button => button.dataset.modelMenuPane === intent.pane.key)
      : itemRefs.current[intent.kind === 'effort' ? 1 : 0]
    ;(cell !== null && cell !== undefined && !cell.disabled ? cell : triggerRef.current)?.focus()
  }, [open, pane, showSearch, mobile, imageControls])

  useEffect(() => {
    const viewport = groupsRef.current
    if (viewport === null) return
    return observeStickyMenuGroups(viewport)
  }, [available, open, pane, filteredGroups])

  useLayoutEffect(() => {
    if (open && pane.kind === 'model' && activeModelIndex >= 0) {
      itemRefs.current[activeModelIndex]?.scrollIntoView({ block: 'nearest' })
    }
  }, [open, pane, activeModelIndex, visibleModels])

  const changeQuery = useCallback((next: string): void => {
    setQuery(next)
    setHighlightedIndex(0)
  }, [])
  const updateQuery = useCallback((event: ChangeEvent<HTMLInputElement>): void => {
    changeQuery(event.target.value)
  }, [changeQuery])
  const dismissToast = useCallback((): void => { setToast(null) }, [])

  if (!available) return null

  const show = (): void => {
    setSelectionFocus(false)
    triggerRef.current?.focus()
    setQuery('')
    setHighlightedIndex(null)
    if (state.current === null) paneFocus.current = 'drill'
    setPane(state.current === null ? MODEL_PANE : ROOT_PANE)
    setOpen(true)
    reload()
  }

  const close = (restoreFocus = false): void => {
    setOpen(false)
    setPane(ROOT_PANE)
    if (restoreFocus) queueMicrotask(() => { triggerRef.current?.focus() })
  }

  const drill = (next: DrilledPane): void => {
    setQuery('')
    setHighlightedIndex(null)
    paneFocus.current = 'drill'
    setPane(next)
  }

  /** Leave a drilled pane for the root one, handing the keyboard back to its cell. */
  const back = (from: DrilledPane): void => {
    paneFocus.current = from
    setPane(ROOT_PANE)
  }

  const controls: ModelMenuControls = {
    locked: locked || busy,
    dismiss: () => {
      close()
      triggerRef.current?.focus()
    },
    reportFailure: (message) => { setToast({ seq: ++toastSeq.current, text: message }) },
  }

  const moveFocus = (offset: number): void => {
    const items = Array.from(menuRef.current?.querySelectorAll<HTMLButtonElement>(
      'button[role="menuitem"]:not([disabled]), button[role="menuitemradio"]:not([disabled]), button[role="switch"]:not([disabled])',
    ) ?? [])
    if (items.length === 0) return
    const active = items.findIndex(item => item === document.activeElement)
    // Focus outside the rows (the trigger, which keeps it while the menu
    // opens) enters at the end the step comes from: the first row forward,
    // the last row backward.
    const next = active === -1
      ? (offset > 0 ? 0 : items.length - 1)
      : (active + offset + items.length) % items.length
    items[next]?.focus()
  }

  const onRootKeyDown = (event: KeyboardEvent<HTMLDivElement>): void => {
    if (event.nativeEvent.isComposing) return
    if (event.key === 'Escape' && open) {
      event.preventDefault()
      // Escape backs out of a drilled pane first, then closes.
      if (pane.kind === 'detail' || (pane.kind !== 'root' && state.current !== null)) back(pane)
      else close(true)
      return
    }
    if (!open) return
    if (pane.kind === 'detail' && event.key === 'Tab') {
      event.preventDefault()
      close(true)
      return
    }
    if (pane.kind === 'model' && showSearch && (event.key === 'ArrowDown' || event.key === 'ArrowUp')) {
      event.preventDefault()
      if (!busy && visibleModels.length > 0) {
        const direction = event.key === 'ArrowDown' ? 1 : -1
        setHighlightedIndex((activeModelIndex + direction + visibleModels.length) % visibleModels.length)
        searchRef.current?.focus()
      }
      return
    }
    // The search field is the model pane's only text input.
    if (pane.kind === 'model' && showSearch && event.target === searchRef.current
      && (event.key === 'Enter' || (event.key === 'Tab' && !event.shiftKey))) {
      if (event.key === 'Tab' && visibleModels.length === 0) return
      event.preventDefault()
      const highlighted = visibleModels[activeModelIndex]
      if (!busy && highlighted !== undefined) choose(highlighted)
      return
    }
    // Tab settles like Enter and Shift+Tab leaves like Escape, so the menu's
    // keys mean what they mean in the composer. Both are consumed: the card
    // keeps the browser's focus traversal out while it is open.
    if (event.key === 'Tab') {
      if (event.shiftKey) {
        event.preventDefault()
        if (pane.kind !== 'root' && state.current !== null) back(pane)
        else close(true)
        return
      }
      // Settling activates the row the keyboard is on; with focus still on the
      // trigger, Tab enters the menu at the value in use instead. Any other
      // control inside the card (a retry button) keeps the browser's traversal,
      // so the keystroke stays unconsumed there.
      const focused = document.activeElement
      const rows = Array.from(menuRef.current?.querySelectorAll<HTMLButtonElement>(
        'button[role="menuitem"]:not([disabled]), button[role="menuitemradio"]:not([disabled]), button[role="switch"]:not([disabled])',
      ) ?? [])
      const row = rows.find(item => item === focused)
      if (row !== undefined) {
        event.preventDefault()
        row.click()
        return
      }
      if (focused !== triggerRef.current) return
      event.preventDefault()
      if (pane.kind === 'model' && showSearch) {
        setHighlightedIndex(null)
        searchRef.current?.focus()
        return
      }
      const checked = menuRef.current?.querySelector<HTMLElement>('[role="menuitemradio"][aria-checked="true"]:not([disabled])')
      ;(checked ?? rows.find(item => !item.disabled))?.focus()
      return
    }
    if (event.key === 'ArrowDown' || event.key === 'ArrowUp') {
      event.preventDefault()
      moveFocus(event.key === 'ArrowDown' ? 1 : -1)
    }
  }

  const onBlur = (event: FocusEvent<HTMLDivElement>): void => {
    // Clicking explanation text can clear focus without leaving its page.
    if (pane.kind === 'detail' && event.relatedTarget === null) return
    if (rootRef.current?.contains(event.relatedTarget) === true
      || menuRef.current?.contains(event.relatedTarget) === true) return
    close()
  }

  const settleSelection = (result: Awaited<ReturnType<ModelSelectInjected['select']>>): void => {
    if (result === undefined) return
    if (result.ok) {
      if (rootRef.current !== null) { setPane(ROOT_PANE); paneFocus.current ??= MODEL_PANE }
      return
    }
    const { error } = result
    toastSeq.current += 1
    setToast({
      seq: toastSeq.current,
      text: error.code === 'session/writer-held'
        ? t('error.sessionInUse')
        : t('error.action', { message: `${error.code}: ${error.message}` }),
    })
  }

  const submit = (selection: ModelSelection): void => {
    lastActionRef.current = 'select'
    // Disabled option rows cannot retain focus while a selection is pending.
    setSelectionFocus(true)
    triggerRef.current?.focus()
    void select(selection).then(result => {
      if (result?.ok) paneFocus.current = pane.kind === 'resolution' || pane.kind === 'aspectRatio' ? pane : MODEL_PANE
      settleSelection(result)
    })
  }

  const choose = (selection: ModelSelection): void => {
    if (state.current?.provider === selection.provider && state.current.model === selection.model) {
      setPane(ROOT_PANE); paneFocus.current = MODEL_PANE
      return
    }
    submit(selection)
  }

  const chooseEffort = (effort: string | undefined): void => {
    if (state.current === null) return
    if (effectiveEffort === effort) {
      setPane(ROOT_PANE); paneFocus.current = EFFORT_PANE
      return
    }
    const selection: ModelSelection = {
      provider: state.current.provider,
      model: state.current.model,
      ...effort === undefined ? {} : { reasoningEffort: effort },
    }
    submit(selection)
  }

  const returnToRoot = (): void => { setPane(ROOT_PANE); paneFocus.current = MODEL_PANE }
  const chooseImageOption = (key: 'resolution' | 'aspectRatio', value: string): void => {
    if (state.current === null || (key === 'resolution' && value !== '1K' && value !== '2K' && value !== '4K')) return
    if (imageOptions[key] === value) {
      returnToRoot()
      return
    }
    const next = key === 'resolution'
      ? { ...imageOptions, resolution: value as '1K' | '2K' | '4K' }
      : { ...imageOptions, aspectRatio: value }
    submit({ provider: state.current.provider, model: state.current.model, imageGeneration: next })
  }

  const imageOptionLabel = (value: string): string => value === 'auto' ? t('image.auto') : value
  const imageLabel = currentChoice?.model.isImageModel === true && imageControls.length > 0
    ? imageControls.map(key => imageOptionLabel(imageOptions[key])).join(' · ')
    : undefined


  const waiting = currentChoice === undefined && state.status === 'loading'
  const modelLabel = waiting
    ? t('trigger.loading')
    : currentChoice?.model.name
      ?? t('trigger.fallback')
  const settingLabel = currentChoice?.model.isImageModel === true ? imageLabel : effortLabel
  const triggerLabel = settingLabel === undefined ? modelLabel : `${modelLabel} · ${settingLabel}`
  const triggerAria = waiting
    ? t('trigger.loading')
    : state.current === null
      ? t('trigger.selectAria')
      : imageLabel !== undefined ? t('trigger.ariaImage', { model: modelLabel, size: imageLabel })
      : effortLabel === undefined
        ? t('trigger.aria', { model: modelLabel })
        : t('trigger.ariaEffort', { model: modelLabel, effort: effortLabel })
  const renderModelLabel = (
    provider: ModelLabelOwner['provider'], model: ModelLabelOwner['model'],
    placement: ModelLabelOwner['placement'], selected: boolean,
  ) => (
    <span data-provider-id={provider.id} data-model-id={model.id}>
      {renderSlot('conversation.input.model.label', {
        provider, model, placement, selected,
      }, {
        fallback: model.badge === undefined ? model.name : (
          <span className={css.badgedName}>
            {placement === 'trigger' ? <><Tag className={css.badge} tone={model.badge.tone}>{resolveText(model.badge.text)}</Tag>{' '}</> : null}
            <span className={css.badgedNameText}>{model.name}</span>
            {placement === 'trigger' ? null : <>{' '}<Tag className={css.badge} tone={model.badge.tone}>{resolveText(model.badge.text)}</Tag></>}
          </span>
        ),
      })}
    </span>
  )
  let itemIndex = 0
  let modelIndex = 0
  const itemRef = () => {
    const at = itemIndex++
    return (node: HTMLButtonElement | null) => { itemRefs.current[at] = node }
  }

  return (
    <div
      ref={rootRef}
      className={css.root}
      onKeyDown={onRootKeyDown}
      onBlur={onBlur}
      onMouseDown={(event) => {
        // WebKit blurs a focused row before click unless the button's mousedown
        // keeps focus. Pressing non-focusable card content (a provider heading,
        // padding, status text) would move focus to the body and close the card
        // through onBlur; other focusable controls, which plugin options may
        // render, keep their default focus, and a detail pane keeps the default
        // so its prose stays selectable.
        // A text target has no `closest`, so it matches neither test.
        const target = event.target as Partial<Element>
        if (target.closest?.('button') != null
          || (pane.kind !== 'detail' && menuRef.current?.contains(event.target as Node) === true
            && target.closest?.('a[href], input, select, textarea, [role="button"], [contenteditable], [tabindex]') === null)
        ) event.preventDefault()
      }}
    >
      <button
        ref={triggerRef}
        type="button"
        className={css.trigger}
        style={anchorStyle}
        aria-label={triggerAria}
        aria-haspopup="menu"
        aria-expanded={open}
        aria-controls={open ? `${id}-menu` : undefined}
        title={triggerLabel}
        aria-busy={busy}
        data-selection-focus={selectionFocus ? '' : undefined}
        onBlur={() => { setSelectionFocus(false) }}
        disabled={locked}
        onClick={() => {
          if (open) {
            close(true)
          } else {
            show()
          }
        }}
      >
        <IconDataOutlineRegular className={css.triggerIcon} size={16} />
        <span className={css.triggerLabel}>
          {currentChoice === undefined ? modelLabel : renderModelLabel(currentChoice.group, currentChoice.model, 'trigger', true)}
        </span>
        {settingLabel !== undefined && <span className={css.triggerEffort}>{settingLabel}</span>}
        {busy
          ? <StateDot state="ongoing" />
          : <IconChevronDownOutlineRegular className={clsx(css.chevron, open && css.chevronOpen)} />}
      </button>

      {/* Portaled to the application document's body so the sidebar and
          column overflow clips cannot crop the card; synthetic events still
          bubble through this React subtree, keeping onKeyDown/onBlur live. */}
      {open && <Portal>
        <MenuSurface
          ref={menuRef}
          data-model-menu=""
          tabIndex={pane.kind === 'detail' ? -1 : undefined}
          id={`${id}-menu`}
          className={clsx(css.menu, (pane.kind === 'root' || pane.kind === 'detail') && css.settingsMenu)}
          style={anchorStyle}
          // A detail pane holds plugin controls and prose, not menu items.
          role={pane.kind === 'model' || pane.kind === 'detail' ? 'group' : 'menu'}
          aria-label={pane.kind === 'detail' ? pane.pane.title : t('menu.aria')}
          aria-busy={state.status === 'loading' || busy}
        >
          {pane.kind === 'root' && (
            <>
              <button ref={itemRef()} type="button" role="menuitem" className={css.cell} onClick={() => { drill(MODEL_PANE) }}>
                <span className={css.cellLabel}>{t('menu.model')}</span>
                <span className={css.cellValue}>
                  {currentChoice === undefined ? modelLabel : renderModelLabel(currentChoice.group, currentChoice.model, 'menu', true)}
                </span>
                <IconChevronRightOutlineRegular className={css.cellChevron} />
              </button>
              {reasoning !== undefined && (
                <button ref={itemRef()} type="button" role="menuitem" className={css.cell} onClick={() => { drill(EFFORT_PANE) }}>
                  <span className={css.cellLabel}>{t('menu.effort')}</span>
                  <span className={css.cellValue}>{effortLabel}</span>
                  <IconChevronRightOutlineRegular className={css.cellChevron} />
                </button>
              )}
              {imageControls.map(key => (
                <button ref={itemRef()} type="button" role="menuitem" className={css.cell} key={key}
                  disabled={busy || (key === 'resolution' ? imageGeneration?.resolutions.length ?? 0 : imageGeneration?.aspectRatios.length ?? 0) < 2}
                  onClick={() => { drill({ kind: key }) }}>
                  <span className={css.cellLabel}>{t(`image.${key}`)}</span>
                  <span className={css.cellValue}>{imageOptionLabel(imageOptions[key])}</span>
                  <IconChevronRightOutlineRegular className={css.cellChevron} />
                </button>
              ))}
              {renderSlot('conversation.input.model.options', { ...controls, openPane: (pane) => { drill({ kind: 'detail', pane }) } })}
            </>
          )}

          {pane.kind === 'model' && (
            <>
              <div className={css.menuHeader}>
                <span>{t('menu.model')}</span>
                <Tooltip label={t('menu.preferences')} side="top">
                  <button type="button" className={css.manage}
                    aria-label={t('menu.preferences')}
                    onClick={() => {
                      window.parent.postMessage({ type: 'wangh:dsh:model-preferences' }, window.location.origin)
                      close()
                    }}>
                    <IconSettingsOutlineRegular />
                  </button>
                </Tooltip>
              </div>
              {showSearch && <div className={css.searchRow}>
                <Input
                  ref={searchRef}
                  className={clsx(css.search, query !== '' && css.searchWithQuery)}
                  type="text"
                  role="searchbox"
                  aria-label={t('search.placeholder')}
                  aria-controls={`${id}-models`}
                  aria-activedescendant={activeModelIndex < 0 ? undefined : `${id}-model-${activeModelIndex}`}
                  placeholder={t('search.placeholder')}
                  value={query}
                  readOnly={busy}
                  onChange={updateQuery}
                />
                {query !== '' && (
                  <button
                    type="button"
                    className={css.searchClear}
                    aria-label={t('search.clear')}
                    disabled={busy}
                    onClick={() => {
                      changeQuery('')
                      searchRef.current?.focus()
                    }}
                  >
                    <IconCloseFillRegular />
                  </button>
                )}
              </div>}
              {state.status === 'loading' && (
                <div className={css.status}>{t('status.loading')}</div>
              )}
              {state.error !== null && lastActionRef.current === 'load' && (
                <div className={css.error}>
                  <span>{t('error.action', { message: state.error })}</span>
                  <button type="button" className={css.retry} onMouseDown={(event) => { event.preventDefault() }}
                    onClick={() => { reload(true) }}>{t('action.reload')}</button>
                </div>
              )}
              {state.failures.map(failure => (
                <div className={css.warning} key={failure.id}>
                  <span>{t('warning.groupLoad', { name: failure.id === 'deepseek-account' ? t('provider.account') : failure.name, message: failure.message })}</span>
                  <button type="button" className={css.retry} onClick={() => { reload(true) }}>{t('retry')}</button>
                </div>
              ))}
              <div
                ref={groupsRef}
                id={`${id}-models`}
                className={clsx(css.groups, 'scrollable')}
                role="menu"
                aria-label={t('menu.model')}
                hidden={filteredGroups.length === 0}
              >
                {filteredGroups.map((displayGroup) => {
                  return (
                    <MenuGroup key={displayGroup.key} label={displayGroup.label} icon={displayGroup.key === 'personal:pinned' ? undefined : <CatalogIcon src={displayGroup.choices.find(choice => choice.group.iconUrl !== undefined)?.group.iconUrl} className={css.providerIcon} />}>
                      {displayGroup.choices.map(({ group, model, selection }) => {
                        const index = modelIndex++
                        const selected = state.current?.provider === group.id && state.current.model === model.id
                        return (
                          <HoverCard key={`${group.id}:${model.id}`} disabled={busy} anchor={(
                          <button
                            ref={itemRef()}
                            type="button"
                            role="menuitemradio"
                            aria-checked={selected}
                            aria-labelledby={`${id}-model-label-${index}`}
                            id={`${id}-model-${index}`}
                            tabIndex={showSearch ? -1 : 0}
                            onFocus={() => { setHighlightedIndex(index) }}
                            data-highlighted={index === activeModelIndex ? '' : undefined}
                            className={clsx(
                              css.option, css.modelOption, selected && css.selected, index === activeModelIndex && css.optionActive,
                            )}
                            onMouseMove={busy || index === activeModelIndex ? undefined : () => {
                              if (showSearch) setHighlightedIndex(index)
                              else itemRefs.current[index]?.focus()
                            }}
                            key={model.id}
                            title={model.name}
                            disabled={busy}
                            onClick={() => { choose(selection) }}
                          >
                            <span className={css.optionCopy}>
                              <span className={css.modelName} id={`${id}-model-label-${index}`}>{renderModelLabel(group, model, 'option', selected)}</span>
                            </span>
                            <ModelModalities model={model} t={t} />
                            <span className={css.check}>
                              {pending?.provider === group.id && pending.model === model.id
                                ? <StateDot state="ongoing" />
                                : selected ? <IconCheckOutlineRegular /> : null}
                            </span>
                          </button>
                          )} content={<div className={css.preview}><strong className={css.previewName}>{model.name}</strong>{model.description && <p className={css.previewDescription} title={model.description}>{model.description}</p>}<div className={css.previewFooter}><ModelPrice model={model} t={t} /><ImageCapabilities model={model} t={t} /></div></div>} />
                        )
                      })}
                    </MenuGroup>
                  )
                })}
              </div>
              {state.status === 'ready' && filteredGroups.length === 0 && (
                <div className={css.empty} role="status">{t(choices.length === 0 ? 'empty.models' : 'search.empty')}</div>
              )}
            </>
          )}

          {(pane.kind === 'resolution' || pane.kind === 'aspectRatio') && imageGeneration !== undefined && (
            <>
              {(pane.kind === 'resolution' ? imageGeneration.resolutions : imageGeneration.aspectRatios).map(value => (
                <button ref={itemRef()} type="button" role="menuitemradio" key={value}
                  aria-checked={imageOptions[pane.kind] === value}
                  aria-busy={state.pending?.imageGeneration?.[pane.kind] === value}
                  className={clsx(css.option, imageOptions[pane.kind] === value && css.selected)}
                  disabled={busy} onClick={() => { chooseImageOption(pane.kind, value) }}>
                  <span className={css.optionCopy}>
                    <span className={css.modelName}>{imageOptionLabel(value)}</span>
                    {value === 'auto' && <span className={css.description}>{t('image.autoDescription')}</span>}
                  </span>
                  <span className={css.check}>{state.pending?.imageGeneration?.[pane.kind] === value
                    ? <StateDot state="ongoing" /> : imageOptions[pane.kind] === value ? <IconCheckOutlineRegular /> : null}</span>
                </button>
              ))}
            </>
          )}

          {pane.kind === 'effort' && (
            <>
              {state.error !== null && lastActionRef.current === 'load' && (
                <div className={css.error}>
                  <span>{t('error.action', { message: state.error })}</span>
                  <button type="button" className={css.retry} onClick={() => { reload(true) }}>{t('action.reload')}</button>
                </div>
              )}
              <div className={clsx(css.groups, 'scrollable')}>
                {effortChoices.length === 0
                  ? <div className={css.empty}>{t('empty.efforts')}</div>
                  : effortChoices.map(level => (
                    <button
                      ref={itemRef()}
                      type="button"
                      role="menuitemradio"
                      aria-checked={effectiveEffort === level.effort}
                      className={clsx(css.option, effectiveEffort === level.effort && css.selected)}
                      key={level.key}
                      disabled={busy}
                      onClick={() => { chooseEffort(level.effort) }}
                    >
                      <span className={css.optionCopy}>
                        <span className={css.modelName}>{level.label}</span>
                      </span>
                      <span className={css.check}>
                        {pending !== null && pending.provider === state.current?.provider
                          && pending.model === state.current.model && pending.reasoningEffort === level.effort
                          ? <StateDot state="ongoing" />
                          : effectiveEffort === level.effort ? <IconCheckOutlineRegular /> : null}
                      </span>
                    </button>
                  ))}
              </div>
            </>
          )}
          {pane.kind === 'detail' && (
            <div className={clsx(css.groups, 'scrollable')}>
              {renderSlot('conversation.input.model.pane', controls, { entryKey: pane.pane.key })}
            </div>
          )}
        </MenuSurface>
      </Portal>}
      {toast !== null && (
        <Toast
          key={toast.seq}
          text={toast.text}
          icon={<IconWarningOutlineRegular />}
          anchor={rootRef.current?.closest<HTMLElement>('[data-composer-card]') ?? null}
          onDone={dismissToast}
        />
      )}
    </div>
  )
}
