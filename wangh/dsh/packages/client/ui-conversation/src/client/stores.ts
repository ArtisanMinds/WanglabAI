/**
 * Per-session chat store shared by conversation and details registrations.
 * The plugin creates its handle at apply time so identity follows the fiber.
 */
import { defineStore, dshEmbedded, type EngineStoreHandle } from '@deepseek-ai/dsh-client-runtime/client'
import type { BilledTurnUsage, BillingSummary, TurnGenerationOptions } from './contract/billing.ts'
import type { DraftFileAttachment } from './contract/attachments.ts'
import type { CallId, ChatStoreState, DetailsMode, OpenFileTarget, SelectionTarget } from './contract/views.ts'

/** Declared action shape used to give the exported factory a stable return type. */
type ChatActions = {
  setTurnProcessOpen: (draft: ChatStoreState, turn: number, seq: number | null) => void
  select: (draft: ChatStoreState, target: SelectionTarget | null) => void
  setDraft: (draft: ChatStoreState, text: string) => void
  setDraftFiles: (draft: ChatStoreState, files: readonly DraftFileAttachment[]) => void
  setView: (draft: ChatStoreState, view: string) => void
  setInspect: (draft: ChatStoreState, target: { callId: CallId } | null) => void
  setFile: (draft: ChatStoreState, target: OpenFileTarget | null) => void
  setWorkspaceDirectory: (draft: ChatStoreState, path: string | null) => void
  setWorkspaceTreeWidth: (draft: ChatStoreState, percent: number) => void
  setDetailsMode: (draft: ChatStoreState, mode: DetailsMode) => void
}

/**
 * Declares the per-session chat state and write surface.
 * @returns the store handle.
 */
export function createChatStore(): EngineStoreHandle<ChatStoreState, ChatActions> {
  return defineStore({
    // Anchored to the contract shape: consumers read the store through
    // PropsStore<ChatStore>'s SnapshotSelectorHook<ChatStoreState>, so init
    // and the contract cannot drift.
    init: (): ChatStoreState => ({
      selection: null,
      draft: '',
      draftFiles: [],
      view: null,
      inspect: null,
      file: null,
      workspaceDirectory: null,
      detailsMode: dshEmbedded() ? 'workspace' : 'details',
    }),
    persist: 'dsh.conversation.chat',
    actions: {
      setTurnProcessOpen: (d, turn: number, seq: number | null) => {
        d.turnProcessOpen ??= {}
        if (seq === null) delete d.turnProcessOpen[String(turn)]
        else d.turnProcessOpen[String(turn)] = seq
      },
      select: (d, target: SelectionTarget | null) => { d.selection = target },
      setDraft: (d, text: string) => { d.draft = text },
      setDraftFiles: (d, files: readonly DraftFileAttachment[]) => { d.draftFiles = files },
      setView: (d, view: string) => { d.view = view },
      setInspect: (d, target: { callId: CallId } | null) => { d.inspect = target },
      setFile: (d, target: OpenFileTarget | null) => { d.file = target },
      setWorkspaceDirectory: (d, path: string | null) => { d.workspaceDirectory = path },
      setWorkspaceTreeWidth: (d, percent: number) => { d.workspaceTreeWidth = percent },
      setDetailsMode: (d, mode: DetailsMode) => { d.detailsMode = mode },
    },
  })
}

/** Session-local upstream billing values shared by the stats and turn-footer entries. */
export interface BillingStoreState {
  /** Latest authoritative summary used by the conversation-wide stats line. */
  summary?: BillingSummary | undefined
  /** Latest authoritative amount observed for each DSH turn. */
  turnCosts: Record<string, string>
  /** Complete request totals for each visible turn, including hosted search. */
  turnUsages: Record<string, BilledTurnUsage>
  turnOptions: Record<string, TurnGenerationOptions>
}

/** Declared action shape for the session-local billing store. */
type BillingActions = {
  apply: (draft: BillingStoreState, summary: BillingSummary) => void
  reset: (draft: BillingStoreState) => void
}

/**
 * Declares non-persisted upstream billing state for one session.
 * @returns the billing store handle.
 */
export function createBillingStore(): EngineStoreHandle<BillingStoreState, BillingActions> {
  return defineStore({
    init: (): BillingStoreState => ({ turnCosts: {}, turnUsages: {}, turnOptions: {} }),
    actions: {
      apply: (draft, summary: BillingSummary) => {
        draft.summary = summary
        draft.turnCosts = summary.state === 'empty' ? {} : { ...summary.turnCosts }
        const options = summary.state === 'empty' ? {} : summary.turnOptions ?? {}
        for (const turn of Object.keys(draft.turnOptions)) if (options[turn] === undefined) delete draft.turnOptions[turn]
        for (const [turn, value] of Object.entries(options)) {
          const previous = draft.turnOptions[turn]
          if (previous?.model !== value.model || previous?.imageGeneration?.resolution !== value.imageGeneration?.resolution
            || previous?.imageGeneration?.aspectRatio !== value.imageGeneration?.aspectRatio) draft.turnOptions[turn] = value
        }
        const next = summary.state === 'empty' ? {} : summary.turnUsages ?? {}
        for (const turn of Object.keys(draft.turnUsages)) {
          if (next[turn] === undefined) delete draft.turnUsages[turn]
        }
        for (const [turn, usage] of Object.entries(next)) {
          // Preserve unchanged turn identities during another turn's settlement.
          const current = draft.turnUsages[turn]
          if (current === undefined) draft.turnUsages[turn] = usage
          else Object.assign(current, usage)
        }
      },
      reset: (draft) => {
        draft.summary = undefined
        draft.turnCosts = {}
        draft.turnUsages = {}
        draft.turnOptions = {}
      },
    },
  })
}
