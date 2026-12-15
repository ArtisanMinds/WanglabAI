/**
 * Trigger candidate menu: renders the InputTriggerService menu store into the
 * conversation.input.overlay anchor. Closed state renders null (the overlay
 * slot stays mounted); groups render in roster order under localized title
 * rows. A pending group keeps showing the items it already had (the reducer
 * retains them across a query refinement) and falls back to two skeleton
 * rows only while it has none; pointer picks route back through
 * the service (combobox pattern — focus never leaves the textarea, so rows
 * are mousedown-handled and the highlight is exposed via
 * aria-activedescendant on the listbox). A row reads title, then the
 * command-name alias when the title is not the name in another letter case
 * (a localized title), then the description right-aligned. A source publishing crumbs gets a breadcrumb
 * header pinned above the scrolling list. Candidates carrying two or more
 * distinct `tab` values list one tab at a time under a tab row (Left/Right or
 * a pointer pick switches it); a highlighted reference row names its Enter
 * key, and a directory row its Tab key.
 */
import { MenuSurface } from '@deepseek-ai/dsh-client-ui-primitives/client'
import { Fragment, useCallback, useEffect, useLayoutEffect, useRef, useState, useSyncExternalStore } from 'react'
import clsx from 'clsx'
import { IconChevronRightOutlineRegular, ReferenceIconRegular, useAnchoredMaxHeight } from '@deepseek-ai/dsh-client-ui-primitives/client'
import type { PropsLocale } from '@deepseek-ai/dsh-client-ui-slots/client'
import css from './MenuView.module.css'
import type { MenuViewInjected } from './slots.ts'
import type { MenuKey } from './locales.ts'
import type { InputTriggerCandidate, InputTriggerCrumb } from '../types.ts'
import { activeTab, listedUnder, menuTabs } from '../core/menu.ts'

/** Full menu props: injected face + the locale seat. */
export type MenuViewProps = MenuViewInjected & PropsLocale<'slash.menu'>

/** Height cap that fits the two headings and eight built-in command rows. */
const MAX_HEIGHT = 400

/**
 * Viewport top margin: the conversation header's 76px block (title row plus
 * view tabs, ui-conversation) plus 8px of air, so a tall list stops below the
 * header instead of sliding under it.
 */
const TOP_MARGIN = 84

/** DOM id of one option row (the aria-activedescendant target). */
function optionId(source: string, index: number): string {
  return `dsh-slash-option-${source}-${index}`
}

/**
 * Render the candidate menu overlay entry.
 * @param props - injected face (the menu store and the pick route); `t` rides the standard locale seat.
 * @returns the dropdown while open; null while closed.
 */
export function MenuView({ menu, headers, onPick, onCrumb, onHover, onTab, onDismiss, t }: MenuViewProps) {
  const state = useSyncExternalStore(
    fn => menu.subscribe(fn),
    () => menu.getSnapshot(),
  )
  const crumbs = useSyncExternalStore(
    fn => headers.subscribe(fn),
    () => headers.getSnapshot(),
  )
  const listRef = useRef<HTMLDivElement>(null)
  const viewportRef = useRef<HTMLDivElement>(null)
  const [hasOverflowBelow, setHasOverflowBelow] = useState(false)
  // The list is bottom-anchored above the composer; clamp the design cap to
  // the space above it, re-measured on every store update (the anchor moves
  // when the composer grows).
  const maxHeight = useAnchoredMaxHeight(listRef, MAX_HEIGHT, state, TOP_MARGIN)
  const updateOverflowHint = useCallback(() => {
    const viewport = viewportRef.current
    setHasOverflowBelow(viewport !== null
      && viewport.scrollTop + viewport.clientHeight < viewport.scrollHeight - 1)
  }, [])
  useLayoutEffect(() => {
    updateOverflowHint()
  }, [state, maxHeight, updateOverflowHint])
  const highlight = state.open ? state.highlight : null
  // Focus stays in the textarea (combobox pattern), so the browser never
  // scrolls the active option into view on keyboard moves — do it here.
  useEffect(() => {
    if (highlight === null) return
    document.getElementById(optionId(highlight.source, highlight.index))
      ?.scrollIntoView({ block: 'nearest' })
  }, [highlight])
  // Dismiss on pointer outside the menu AND outside the composer card
  // (clicking the textarea or bottom bar must not close the menu).
  useEffect(() => {
    if (!state.open) return
    const onPointerDown = (ev: PointerEvent): void => {
      const target = ev.target as Node
      if (listRef.current?.contains(target)) return
      const composerCard = listRef.current?.closest('[data-composer-card]')
      if (composerCard?.contains(target)) return
      onDismiss()
    }
    document.addEventListener('pointerdown', onPointerDown, true)
    return () => { document.removeEventListener('pointerdown', onPointerDown, true) }
  }, [state.open, onDismiss])
  if (!state.open) return null
  const tabs = menuTabs(state.groups)
  const tab = activeTab(state)
  return (
    // The listbox role sits on the scrolling viewport, not this shell: a
    // breadcrumb header is not an option, and a listbox may not carry one.
    <MenuSurface
      ref={listRef}
      className={css.menu}
      style={{ maxHeight }}
      data-trigger-menu=""
      data-overflow-below={hasOverflowBelow || undefined}
    >
      {tabs.length > 0 && (
        <div className={css.tabs} data-trigger-tabs="">
          <div className={css.tabList} role="tablist" aria-label={t('tabs.aria')}>
            {tabs.map(value => (
              <button
                key={value}
                type="button"
                role="tab"
                aria-selected={value === tab}
                className={clsx(css.tab, value === tab && css.tabActive)}
                // mousedown, not click: the composer keeps focus, same as a row.
                onMouseDown={(ev) => {
                  ev.preventDefault()
                  onTab(value)
                }}
              >
                {value}
              </button>
            ))}
          </div>
          <span className={css.tabsHint} aria-hidden>{t('tabs.hint')}</span>
        </div>
      )}
      {state.groups.map((group) => {
        const trail = crumbs.get(group.source)
        return trail === undefined ? null : (
          <Breadcrumbs
            key={group.source}
            source={group.source}
            trail={trail}
            showParent={state.hit?.trigger === '@'}
            onCrumb={onCrumb}
            t={t}
          />
        )
      })}
      <div
        ref={viewportRef}
        className={css.viewport}
        role="listbox"
        aria-label={t('suggestions.aria')}
        aria-activedescendant={highlight !== null ? optionId(highlight.source, highlight.index) : undefined}
        onScroll={updateOverflowHint}
      >
        {state.groups.map(group => (group.status === 'ready' && !group.items.some(item => listedUnder(item, tab)))
          ? null
          : (
            <Fragment key={group.source}>
              {/* Source names key the dictionary open-endedly: the lookup chain
                  returns an unknown key verbatim, so an unregistered source
                  shows its raw name — hence the cast past the typed key union. */}
              {group.showGroupTitle === false || group.items.some(item => item.section !== undefined)
                ? null
                : <div className={css.groupTitle} role="presentation" data-source={group.source}>{t(group.source as MenuKey)}</div>}
              {group.status === 'pending' && group.items.length === 0
                ? (
                  <div role="status" aria-label={t('loading')} data-source={group.source}>
                    <div className={css.skeletonRow}><span className={css.skeletonBar} style={{ width: '32%' }} /></div>
                    <div className={css.skeletonRow}><span className={css.skeletonBar} style={{ width: '48%' }} /></div>
                  </div>
                )
                : group.items.map((item, index) => {
                  if (!listedUnder(item, tab)) return null
                  const active = highlight !== null && highlight.source === group.source && highlight.index === index
                  return (
                    <Fragment key={optionId(group.source, index)}>
                      {item.section !== undefined && item.section !== previousListed(group.items, index, tab)?.section
                        ? <div className={css.sectionTitle} role="presentation">{item.section}</div>
                        : null}
                      <button
                        id={optionId(group.source, index)}
                        type="button"
                        role="option"
                        aria-selected={active}
                        className={clsx(css.item, active && css.active)}
                        // mousedown, not click: the textarea keeps focus (combobox
                        // pattern) — preventing default stops the focus steal, and the
                        // pick runs before any blur-driven teardown.
                        onMouseDown={(ev) => {
                          ev.preventDefault()
                          onPick(group.source, index)
                        }}
                        // mousemove, not mouseenter: real pointer motion moves the
                        // shared highlight; keyboard scrolling rows under a resting
                        // pointer must not steal it back.
                        onMouseMove={active ? undefined : () => { onHover(group.source, index) }}
                      >
                        {item.icon !== undefined && (
                          <span className={css.itemIcon} aria-hidden>
                            {typeof item.icon === 'string'
                              ? <ReferenceIconRegular kind={item.icon} path={item.icon === 'file' ? item.name : undefined} size={14} />
                              : <item.icon size={14} />}
                          </span>
                        )}
                        <span className={css.itemName}>{item.label ?? item.name}</span>
                        {item.label !== undefined && item.label.toLowerCase() !== item.name.toLowerCase() && (
                          <span className={css.itemAlias}>{item.name}</span>
                        )}
                        {item.description !== undefined && <span className={css.itemDescription}>{item.description}</span>}
                        {active && item.drill !== true && typeof item.icon === 'string' && (
                          <span className={css.trailing} data-trigger-pick-hint="" aria-hidden>
                            {/* Visual hint only: Tab (or Enter) settles the highlighted reference row, matching the folder drill key. */}
                            <span className={css.drillHintText}>{t('pick.hint')}</span>
                            <kbd className={css.drillHint}>{t('pick.key')}</kbd>
                          </span>
                        )}
                        {item.drill === true && (
                          <span className={css.trailing}>
                            {/* Visual hint only: Tab drills the highlighted row (the
                                keyboard twin of the chevron, which owns the aria label). */}
                            <span className={css.drillHintText} aria-hidden>{t('drill.hint')}</span>
                            <kbd className={css.drillHint} aria-hidden>{t('drill.key')}</kbd>
                            <span
                              role="button"
                              aria-label={t('drill.aria')}
                              className={css.drill}
                              // mousedown so the composer keeps focus, same as the row;
                              // stopPropagation keeps the row's settling pick out of it.
                              onMouseDown={(ev) => {
                                ev.preventDefault()
                                ev.stopPropagation()
                                onPick(group.source, index, 'drill')
                              }}
                            >
                              <IconChevronRightOutlineRegular size={12} />
                            </span>
                          </span>
                        )}
                      </button>
                    </Fragment>
                  )
                })}
            </Fragment>
          ))}
      </div>
    </MenuSurface>
  )
}

function Breadcrumbs({ source, trail, showParent, onCrumb, t }: {
  source: string
  trail: readonly InputTriggerCrumb[]
  showParent: boolean
  onCrumb: MenuViewInjected['onCrumb']
  t: MenuViewProps['t']
}) {
  const crumbTrailRef = useRef<HTMLDivElement>(null)
  const crumbPath = trail.map(crumb => crumb.label).join('/')
  // Like DirectoryBrowser, expose the current end of the trail on navigation.
  useEffect(() => {
    const row = crumbTrailRef.current
    if (row !== null) row.scrollLeft = row.scrollWidth
  }, [crumbPath])
  const parentIndex = trail.findIndex(crumb => crumb.current === true) - 1

  return (
    <nav className={css.crumbs} aria-label={t('crumbs.aria')}>
      <div className={css.crumbTrail} ref={crumbTrailRef}>
        {trail.map((crumb, index) => (
          <Fragment key={`${String(index)}-${crumb.label}`}>
            {index > 0 && <span className={css.crumbSeparator} aria-hidden><IconChevronRightOutlineRegular /></span>}
            <button
              type="button"
              className={clsx(css.crumb, crumb.current === true && css.crumbCurrent)}
              aria-current={crumb.current === true ? 'location' : undefined}
              disabled={crumb.current === true}
              title={crumb.label}
              onMouseDown={ev => ev.preventDefault()}
              onClick={() => onCrumb(source, index)}
            >
              {crumb.label}
            </button>
          </Fragment>
        ))}
      </div>
      {showParent && parentIndex >= 0 && (
        <button
          type="button"
          className={clsx(css.crumb, css.crumbParent)}
          aria-keyshortcuts="Alt+ArrowUp"
          onMouseDown={ev => ev.preventDefault()}
          onClick={() => onCrumb(source, parentIndex)}
        >
          <span className={css.drillHintText}>{t('crumbs.parent')}</span>
          <kbd className={css.drillHint} aria-hidden>{t('crumbs.parentAltKey')}</kbd>
          <kbd className={css.drillHint} aria-hidden>{t('crumbs.parentUpKey')}</kbd>
        </button>
      )}
    </nav>
  )
}

/** The nearest earlier candidate listed under the same tab, for section-title changes. */
function previousListed(
  items: readonly InputTriggerCandidate[], index: number, tab: string | undefined,
): InputTriggerCandidate | undefined {
  for (let i = index - 1; i >= 0; i--) {
    const item = items[i]
    if (item !== undefined && listedUnder(item, tab)) return item
  }
  return undefined
}
