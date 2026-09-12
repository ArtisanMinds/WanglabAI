/**
 * The root entry's transient layout store: column widths, terminal height,
 * and open state in px/booleans. The module exports the factory only — a
 * module-level handle would pin the store's identity in the module
 * cache (a de-facto singleton surviving plugin reloads). register() receives
 * the factory (exclusive use: the framework instantiates per entry), AppFrame
 * derives its PropsStore share from the return type, and the service face
 * receives the bound actions through the registration's inject hook.
 */
import { defineStore, type EngineStoreHandle } from '@deepseek-ai/dsh-client-runtime/client'
import {
  clampWidth, DETAILS_DEFAULT, DETAILS_MAX, DETAILS_MIN,
  SIDEBAR_DEFAULT, SIDEBAR_MAX, SIDEBAR_MIN,
} from './columns.ts'

/** Initial height of the interactive bottom terminal row. */
export const TERMINAL_DEFAULT_HEIGHT = 280
/** Lower drag bound of the interactive bottom terminal row. */
export const TERMINAL_MIN_HEIGHT = 160

/**
 * Layout store state: panel geometry and visibility, plus the narrow-viewport
 * pair — `narrow` mirrors AppFrame's breakpoint reading
 * (viewport < SIDEBAR_AUTO_COLLAPSE) so toggleSidebar can pick semantics, and
 * `narrowExpanded` is the manual override that re-expands the auto-collapsed
 * sidebar over the squeezed center without rewriting the width preference.
 */
type LayoutState = {
  sidebar: number
  details: number
  detailsWidth: number
  terminalOpen: boolean
  terminalHeight: number
  narrow: boolean
  narrowExpanded: boolean
}

/**
 * Annotation twin of the actions literal below (the export needs a declared
 * return type); drift fails assignability at the defineStore call.
 */
type LayoutActions = {
  setSidebar: (draft: LayoutState, px: number) => void
  setDetails: (draft: LayoutState, px: number, ceiling?: number) => void
  toggleSidebar: (draft: LayoutState) => void
  setNarrow: (draft: LayoutState, narrow: boolean) => void
  openDetails: (draft: LayoutState, toggle?: boolean) => void
  closeDetails: (draft: LayoutState) => void
  openTerminal: (draft: LayoutState, toggle?: boolean) => void
  closeTerminal: (draft: LayoutState) => void
  setTerminalHeight: (draft: LayoutState, px: number) => void
}

/**
 * Create the layout panel store handle. Details width and terminal height
 * survive closing their panels.
 * Actions are the complete write set and keep drag writes inside their lower
 * bounds; AppFrame applies the viewport-relative terminal ceiling. Below the
 * auto-collapse breakpoint (AppFrame feeds setNarrow) the sidebar toggle
 * flips the narrowExpanded override instead of the preference.
 * @returns the store handle (spec + type + identity + factory in one).
 */
export function createLayoutStore(): EngineStoreHandle<LayoutState, LayoutActions>  {
  const handle = defineStore({
    init: (): LayoutState => ({
      sidebar: SIDEBAR_DEFAULT,
      details: 0,
      detailsWidth: DETAILS_DEFAULT,
      terminalOpen: false,
      terminalHeight: TERMINAL_DEFAULT_HEIGHT,
      narrow: false,
      narrowExpanded: false,
    }),
    actions: {
      setSidebar: (d, px: number) => { d.sidebar = clampWidth(px, SIDEBAR_MIN, SIDEBAR_MAX) },
      setDetails: (d, px: number, ceiling: number = DETAILS_MAX) => {
        d.details = clampWidth(px, DETAILS_MIN, ceiling)
        if (d.details > 0) d.detailsWidth = d.details
      },
      // Narrow toggles flip only the override: the width preference survives
      // untouched, so re-widening restores the pre-squeeze layout.
      toggleSidebar: (d) => {
        if (d.narrow) d.narrowExpanded = !d.narrowExpanded
        else d.sidebar = d.sidebar === 0 ? SIDEBAR_DEFAULT : 0
      },
      // Crossing the breakpoint in either direction drops the override: the
      // narrow default is auto-collapsed, the wide state is the preference.
      setNarrow: (d, narrow: boolean) => {
        if (d.narrow === narrow) return
        d.narrow = narrow
        d.narrowExpanded = false
      },
      openDetails: (d, toggle = false) => {
        if (toggle && d.details !== 0) d.details = 0
        else if (d.details === 0) d.details = d.detailsWidth
      },
      closeDetails: (d) => { d.details = 0 },
      openTerminal: (d, toggle = false) => { d.terminalOpen = toggle ? !d.terminalOpen : true },
      closeTerminal: (d) => { d.terminalOpen = false },
      setTerminalHeight: (d, px: number) => {
        d.terminalHeight = Math.max(TERMINAL_MIN_HEIGHT, Math.round(px))
      },
    },
  })
  return handle
}
