/**
 * ModelSelect: the composer's named model seat (`conversation.input.model`).
 * Two-level selection per figma 496:26454's MenuDropdown: the root menu is
 * the Model / Effort row pair (label + current value + a right chevron),
 * each drilling into its own list — the provider-grouped model list over
 * the shared directory, and the effort levels. The trigger (313:14108's
 * ToggleButton) shows both: model name + effort in the caption tone.
 * Data and submission ride one per-session ModelDirectory; exact-model
 * reasoning metadata and the selected effort come from the Host rather than
 * a client-owned vocabulary. A rejected selection
 * announces through the shared transient Toast anchored to the composer
 * card; the in-menu strip with Retry remains the catalog-load surface.
 */
import {
  useEffect, useId, useLayoutEffect, useMemo, useRef, useState, useSyncExternalStore,
  type KeyboardEvent, type FocusEvent,
} from 'react'
import clsx from 'clsx'
import { ArrowRight, Type } from 'lucide-react'
import type {
  ModelProviderGroup, ModelReasoningEffort, ModelSelection,
} from '@deepseek-ai/dsh-api-remotes/client'
import {
  IconCheckOutline16, IconChevronDownOutline14, IconChevronRightOutline14,
  HoverCard, IconAgentPresetOutline16, IconImageOutline16, IconSettingsOutline16, IconWarningOutline16, Toast, Tooltip,
} from '@deepseek-ai/dsh-client-ui-primitives'
import type { PropsLocale } from '@deepseek-ai/dsh-client-ui-slots'
import type { ModelSelectInjected } from './slots.ts'
import css from './ModelSelect.module.css'

/** Which pane the dropdown shows: the two-row root or one drilled-in list. */
type Pane = 'root' | 'model' | 'effort' | 'resolution' | 'aspectRatio'

/** One explicit effort row advertised by the selected model. */
interface EffortChoice {
  key: string
  effort: string
  label: string
  description?: string
}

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
      {(src === undefined || failed) && <IconAgentPresetOutline16 size={14} />}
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

const INPUT_MODALITIES = [
  { id: 'text', Icon: Type },
  { id: 'image', Icon: IconImageOutline16 },
] as const
const OUTPUT_MODALITIES = INPUT_MODALITIES

function ModelModalities({ model, t }: {
  model: ModelChoice['model']
} & PropsLocale<'model'>) {
  const groups = [
    { direction: 'input', choices: INPUT_MODALITIES, active: model.inputModalities ?? [] },
    { direction: 'output', choices: OUTPUT_MODALITIES, active: model.outputModalities ?? [] },
  ] as const
  return (
    <span className={css.modalities}>
      {groups.map(({ direction, choices, active }) => (
        <span className={css.modalityGroup} key={direction} aria-label={t(`modality.${direction}`)}>
          {direction === 'output' && <ArrowRight className={css.modalityArrow} size={12} aria-hidden="true" />}
          {choices.map(({ id, Icon }) => {
            const enabled = (active as readonly string[]).includes(id)
            const label = `${t(`modality.${direction}`)}: ${t(`modality.${id}`)}${enabled ? '' : ` (${t('modality.unsupported')})`}`
            return (
              <span className={clsx(css.modality, enabled && css.modalityEnabled)}
                role="img" aria-label={label} title={label} key={id}>
                <span aria-hidden="true"><Icon size={14} /></span>
              </span>
            )
          })}
        </span>
      ))}
    </span>
  )
}

function ModelPrice({ price, t }: {
  price: ModelChoice['model']['price']
} & PropsLocale<'model'>) {
  if (price === undefined || price.mode === 'unavailable') {
    return <div className={css.previewPrice}>{t('price.unavailable')}</div>
  }
  const input = price.mode === 'request' ? 0 : price.input
  const output = price.mode === 'request' ? price.request : price.output
  return (
    <div className={css.previewPrice}>
      <span>{t('price.input')} {input} | {t('price.output')} {output}</span>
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
  { locked, available, directory, load, select, t }:
  ModelSelectInjected & { locked: boolean } & PropsLocale<'model'>,
) {
  const state = useSyncExternalStore(
    directory.subscribe,
    directory.getSnapshot,
  )
  const [open, setOpen] = useState(false)
  const [pane, setPane] = useState<Pane>('root')
  // The in-menu error strip serves catalog loads (its Retry re-runs the
  // load); a rejected SELECTION announces through the transient toast
  // instead, so the strip renders only while the latest failure-capable
  // action was a load.
  const lastActionRef = useRef<'load' | 'select'>('load')
  const [toast, setToast] = useState<{ seq: number; text: string } | null>(null)
  const toastSeq = useRef(0)
  const rootRef = useRef<HTMLDivElement | null>(null)
  const triggerRef = useRef<HTMLButtonElement | null>(null)
  const modelListRef = useRef<HTMLDivElement | null>(null)
  const positionedModelListRef = useRef(false)
  const itemRefs = useRef<(HTMLButtonElement | null)[]>([])
  const mountedDirectoryRef = useRef<typeof directory | null>(null)
  const id = useId()

  const displayGroups = useMemo<readonly DisplayGroup[]>(() => {
    const byLabel = new Map<string, DisplayGroup>()
    const seenModels = new Set<string>()
    for (const group of state.groups) {
      for (const model of group.models) {
        const modelKey = `${group.id}:${model.id}`
        // A provider may expose the same model through a native and an alias
        // route.  It is still one OpenWebUI-managed choice; rendering it twice
        // makes the tag look like a repeated heading and makes selection
        // appear to change when it has not.
        if (seenModels.has(modelKey)) continue
        seenModels.add(modelKey)
        const { key, label } = displayGroupLabel(
          model.groupLabel ?? group.label ?? group.name,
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
  const selectedIndex = state.current === null
    ? -1
    : choices.findIndex(c => c.selection.provider === state.current?.provider && c.selection.model === state.current.model)
  const currentChoice = choices[selectedIndex]
  const imageGeneration = currentChoice?.model.imageGeneration
  const imageOptions = state.current?.imageGeneration ?? { resolution: '1K', aspectRatio: 'auto' }
  const reasoning = currentChoice?.model.isImageModel === true ? undefined : currentChoice?.model.reasoning
  const currentEffort = state.current?.reasoningEffort
  const effectiveEffort = currentEffort !== undefined
    && reasoning?.efforts.some(level => level.id === currentEffort)
    ? currentEffort
    : currentChoice === undefined ? undefined : initialReasoningEffort(currentChoice.model)
  const effortLabel = reasoning === undefined
    ? undefined
    : effectiveEffort === undefined
      ? undefined
      : reasoning.efforts.find(level => level.id === effectiveEffort)?.name ?? effectiveEffort
  const effortChoices = useMemo<readonly EffortChoice[]>(() => reasoning === undefined
    ? []
    : reasoning.efforts.map((effort: ModelReasoningEffort) => ({
      key: `effort:${effort.id}`,
      effort: effort.id,
      label: effort.name,
      ...effort.description === undefined ? {} : { description: effort.description },
    })), [reasoning])
  const busy = state.status === 'selecting'

  const reload = (force = false): void => {
    lastActionRef.current = 'load'
    load(force)
  }

  // Each session loads its own selection; remounts reuse a fresh Host result.
  useEffect(() => {
    if (!available || (mountedDirectoryRef.current === directory && state.status !== 'idle')) return
    mountedDirectoryRef.current = directory
    lastActionRef.current = 'load'
    load()
  }, [available, directory, load, state.status])

  useLayoutEffect(() => {
    if (!open || pane !== 'model') {
      positionedModelListRef.current = false
      return
    }
    if (positionedModelListRef.current) return
    const list = modelListRef.current
    const selected = list?.querySelector<HTMLButtonElement>('[aria-checked="true"]')
    if (list === null || selected === undefined || selected === null) return
    // Move only the menu viewport, before paint, without scrolling the chat.
    const listRect = list.getBoundingClientRect()
    const selectedRect = selected.getBoundingClientRect()
    list.scrollTop += selectedRect.top - listRect.top - (list.clientHeight - selectedRect.height) / 2
    positionedModelListRef.current = true
  }, [open, pane, choices, state.current])

  useEffect(() => {
    if (!open) return
    const closeOutside = (event: MouseEvent): void => {
      if (!rootRef.current?.contains(event.target as Node)) setOpen(false)
    }
    document.addEventListener('mousedown', closeOutside)
    return () => { document.removeEventListener('mousedown', closeOutside) }
  }, [open])

  if (!available) return null

  const show = (): void => {
    setPane('root')
    setOpen(true)
    reload()
  }

  const close = (restoreFocus = false): void => {
    setOpen(false)
    setPane('root')
    if (restoreFocus) queueMicrotask(() => { triggerRef.current?.focus() })
  }

  const moveFocus = (offset: number): void => {
    const items = itemRefs.current.filter(item => item !== null)
    if (items.length === 0) return
    const active = items.findIndex(item => item === document.activeElement)
    const selected = items.findIndex(item => item?.getAttribute('aria-checked') === 'true')
    const next = active < 0
      ? selected >= 0 ? selected : offset > 0 ? 0 : items.length - 1
      : (active + offset + items.length) % items.length
    items[next]?.focus()
  }

  const onRootKeyDown = (event: KeyboardEvent<HTMLDivElement>): void => {
    if (event.key === 'Escape' && open) {
      event.preventDefault()
      // Escape backs out of a drilled pane first, then closes.
      if (pane !== 'root') setPane('root')
      else close(true)
      return
    }
    if (!open) return
    if (event.key === 'ArrowDown' || event.key === 'ArrowUp') {
      event.preventDefault()
      moveFocus(event.key === 'ArrowDown' ? 1 : -1)
    }
  }

  const onBlur = (event: FocusEvent<HTMLDivElement>): void => {
    if (event.relatedTarget instanceof Node && !rootRef.current?.contains(event.relatedTarget)) close()
  }

  const returnToRoot = (): void => {
    triggerRef.current?.focus({ preventScroll: true })
    setPane('root')
  }

  const settleSelection = (accepted: boolean): void => {
    if (accepted) {
      if (rootRef.current?.querySelector('[role="menu"]')) returnToRoot()
      return
    }
    const message = directory.getSnapshot().error
    if (message !== null) {
      toastSeq.current += 1
      setToast({ seq: toastSeq.current, text: t('error.action', { message }) })
    }
  }

  const choose = (selection: ModelSelection): void => {
    if (state.current?.provider === selection.provider && state.current.model === selection.model) {
      returnToRoot()
      return
    }
    lastActionRef.current = 'select'
    void select(selection).then(settleSelection)
  }

  const chooseEffort = (effort: string | undefined): void => {
    if (state.current === null) return
    if (effectiveEffort === effort) {
      returnToRoot()
      return
    }
    const selection: ModelSelection = {
      provider: state.current.provider,
      model: state.current.model,
      ...effort === undefined ? {} : { reasoningEffort: effort },
    }
    lastActionRef.current = 'select'
    void select(selection).then(settleSelection)
  }

  const chooseImageOption = (key: 'resolution' | 'aspectRatio', value: string): void => {
    if (state.current === null || (key === 'resolution' && value !== '1K' && value !== '2K')) return
    if (imageOptions[key] === value) {
      returnToRoot()
      return
    }
    const next = key === 'resolution'
      ? { ...imageOptions, resolution: value as '1K' | '2K' }
      : { ...imageOptions, aspectRatio: value }
    lastActionRef.current = 'select'
    void select({ provider: state.current.provider, model: state.current.model, imageGeneration: next }).then(settleSelection)
  }

  const imageOptionLabel = (value: string): string => value === 'auto' ? t('image.auto') : value
  const imageLabel = currentChoice?.model.isImageModel === true
    ? `${imageOptions.resolution} · ${imageOptionLabel(imageOptions.aspectRatio)}`
    : undefined

  const modelLabel = currentChoice?.model.name ?? t('trigger.fallback')
  const settingLabel = imageLabel ?? effortLabel
  const triggerLabel = settingLabel === undefined ? modelLabel : `${modelLabel} · ${settingLabel}`
  const triggerAria = currentChoice === undefined
    ? t('trigger.selectAria')
    : imageLabel !== undefined
      ? t('trigger.ariaImage', { model: modelLabel, size: imageLabel })
      : effortLabel === undefined
      ? t('trigger.aria', { model: modelLabel })
      : t('trigger.ariaEffort', { model: modelLabel, effort: effortLabel })
  itemRefs.current = []
  let itemIndex = 0
  const itemRef = () => {
    const at = itemIndex++
    return (node: HTMLButtonElement | null) => { itemRefs.current[at] = node }
  }

  return (
    <div ref={rootRef} className={css.root} onKeyDown={onRootKeyDown} onBlur={onBlur}>
      <button
        ref={triggerRef}
        data-model-selector=""
        type="button"
        className={css.trigger}
        aria-label={triggerAria}
        aria-haspopup="menu"
        aria-expanded={open}
        aria-controls={open ? `${id}-menu` : undefined}
        title={triggerLabel}
        disabled={locked}
        onClick={() => {
          if (open) {
            close()
          } else {
            show()
          }
        }}
      >
        <span className={css.triggerLabel}>{modelLabel}</span>
        {settingLabel !== undefined && <span className={css.triggerEffort}>{settingLabel}</span>}
        <IconChevronDownOutline14 className={clsx(css.chevron, open && css.chevronOpen)} />
      </button>

      {open && (
        <div
          id={`${id}-menu`}
          className={css.menu}
          role="menu"
          aria-label={t('menu.aria')}
          aria-busy={state.status === 'loading' || busy}
        >
          {pane === 'root' && (
            <>
              <button ref={itemRef()} type="button" role="menuitem" className={css.cell} onClick={() => { setPane('model') }}>
                <span className={css.cellLabel}>{t('menu.model')}</span>
                <span className={css.cellValue}>{modelLabel}</span>
                <IconChevronRightOutline14 className={css.cellChevron} />
              </button>
              {reasoning !== undefined && (
                <button ref={itemRef()} type="button" role="menuitem" className={css.cell} onClick={() => { setPane('effort') }}>
                  <span className={css.cellLabel}>{t('menu.effort')}</span>
                  {effortLabel !== undefined && <span className={css.cellValue}>{effortLabel}</span>}
                  <IconChevronRightOutline14 className={css.cellChevron} />
                </button>
              )}
              {imageGeneration !== undefined && (['resolution', 'aspectRatio'] as const).map(key => (
                <button ref={itemRef()} type="button" role="menuitem" className={css.cell} key={key}
                  onClick={() => { setPane(key) }}>
                  <span className={css.cellLabel}>{t(`image.${key}`)}</span>
                  <span className={css.cellValue}>{imageOptionLabel(imageOptions[key])}</span>
                  <IconChevronRightOutline14 className={css.cellChevron} />
                </button>
              ))}
            </>
          )}

          {pane === 'model' && (
            <>
              <div className={css.menuHeader}>
                <span>{t('menu.model')}</span>
                <Tooltip label={t('menu.preferences')} side="top">
                  <button ref={itemRef()} type="button" role="menuitem" className={css.manage}
                    aria-label={t('menu.preferences')}
                    onClick={() => {
                      window.parent.postMessage({ type: 'wangh:dsh:model-preferences' }, window.location.origin)
                      close()
                    }}>
                    <IconSettingsOutline16 />
                  </button>
                </Tooltip>
              </div>
              {state.status === 'loading' && choices.length === 0 && (
                <div className={css.status}>{t('status.loading')}</div>
              )}
              {state.error !== null && lastActionRef.current === 'load' && (
                <div className={css.error}>
                  <span>{t('error.action', { message: state.error })}</span>
                  <button type="button" className={css.retry} onClick={() => { reload(true) }}>{t('retry')}</button>
                </div>
              )}
              {state.failures.map(failure => (
                <div className={css.warning} key={failure.id}>
                  <span>{t('warning.groupLoad', { name: failure.name, message: failure.message })}</span>
                  <button type="button" className={css.retry} onClick={() => { reload(true) }}>{t('retry')}</button>
                </div>
              ))}
              <div ref={modelListRef} className={clsx(css.groups, 'scrollable')}>
                {displayGroups.map((displayGroup, groupIndex) => {
                  const headingId = `${id}-group-${groupIndex}`
                  const groupIcon = displayGroup.choices.find(({ group }) => group.iconUrl !== undefined)?.group.iconUrl
                  return (
                    <section role="group" aria-labelledby={headingId} className={css.group} key={displayGroup.key}>
                      <div className={css.groupTitle} id={headingId}>
                        {displayGroup.key !== 'personal:pinned' && <CatalogIcon
                          src={groupIcon}
                          className={css.providerIcon}
                        />}
                        <span>{displayGroup.label}</span>
                      </div>
                      {displayGroup.choices.map(({ group, model }) => {
                        const selected = state.current?.provider === group.id && state.current.model === model.id
                        return (
                          <HoverCard
                            key={`${group.id}:${model.id}`}
                            side="left"
                            disabled={busy}
                            anchor={(
                              <button
                                ref={itemRef()}
                                type="button"
                                role="menuitemradio"
                                aria-label={model.name}
                                aria-checked={selected}
                                className={clsx(css.option, selected && css.selected)}
                                disabled={busy}
                                onClick={() => {
                                  const reasoningEffort = initialReasoningEffort(model)
                                  choose({
                                    provider: group.id,
                                    model: model.id,
                                    ...reasoningEffort === undefined
                                      ? {}
                                      : { reasoningEffort },
                                  })
                                }}
                              >
                                <span className={css.optionCopy}>
                                  <span className={css.modelName}>{model.name}</span>
                                </span>
                                <ModelModalities model={model} t={t} />
                                <span className={css.check} aria-hidden="true">
                                  {selected ? <IconCheckOutline16 /> : null}
                                </span>
                              </button>
                            )}
                            content={(
                              <div className={css.preview}>
                                <div className={css.previewName}>{model.name}</div>
                                {model.description !== undefined && (
                                  <div className={css.previewDescription}>{model.description}</div>
                                )}
                                <ModelPrice price={model.price} t={t} />
                              </div>
                            )}
                          />
                        )
                      })}
                    </section>
                  )
                })}
              </div>
              {state.status === 'ready' && choices.length === 0 && (
                <div className={css.empty}>{t('empty.models')}</div>
              )}
            </>
          )}

          {(pane === 'resolution' || pane === 'aspectRatio') && imageGeneration !== undefined && (
            <>
              {(pane === 'resolution' ? imageGeneration.resolutions : imageGeneration.aspectRatios).map(value => (
                <button ref={itemRef()} type="button" role="menuitemradio" key={value}
                  aria-checked={imageOptions[pane] === value}
                  className={clsx(css.option, imageOptions[pane] === value && css.selected)}
                  disabled={busy} onClick={() => { chooseImageOption(pane, value) }}>
                  <span className={css.optionCopy}>
                    <span className={css.modelName}>{imageOptionLabel(value)}</span>
                    {value === 'auto' && <span className={css.description}>{t('image.autoDescription')}</span>}
                  </span>
                  <span className={css.check}>{imageOptions[pane] === value ? <IconCheckOutline16 /> : null}</span>
                </button>
              ))}
            </>
          )}

          {pane === 'effort' && (
            <>
              {state.error !== null && lastActionRef.current === 'load' && (
                <div className={css.error}>
                  <span>{t('error.action', { message: state.error })}</span>
                  <button type="button" className={css.retry} onClick={() => { reload(true) }}>{t('action.reload')}</button>
                </div>
              )}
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
                      {level.description !== undefined && (
                        <span className={css.description}>{level.description}</span>
                      )}
                    </span>
                    <span className={css.check}>
                      {effectiveEffort === level.effort ? <IconCheckOutline16 /> : null}
                    </span>
                  </button>
                ))}
            </>
          )}
        </div>
      )}
      {toast !== null && (
        <Toast
          key={toast.seq}
          text={toast.text}
          icon={<IconWarningOutline16 />}
          anchor={rootRef.current?.closest<HTMLElement>('[data-composer-card]') ?? null}
          onDone={() => { setToast(null) }}
        />
      )}
    </div>
  )
}
