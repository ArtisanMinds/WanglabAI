/** New API receipt reader shared by one retained Session and all of its statistics. */
import { createSnapshotStore, type ObservableSnapshot } from '@deepseek-ai/dsh-client-store'
import type { SessionBinding } from '@deepseek-ai/dsh-api-session-controller/client'
import type { BilledTurnUsage, BillingSummary, BillingToolUsage, TurnGenerationOptions } from '@deepseek-ai/dsh-client-ui-conversation/client'

function billedUsage(value: unknown): BilledTurnUsage {
  if (typeof value !== 'object' || value === null || Array.isArray(value)) throw new Error('Invalid billing response')
  const usage = value as BilledTurnUsage
  const counts = [usage.uncachedInputTokens, usage.cacheReadTokens, usage.cacheWriteTokens, usage.outputTokens]
  if (!counts.every(count => Number.isSafeInteger(count) && count >= 0)
    || !Number.isSafeInteger(usage.totalTokens)
    || usage.totalTokens !== counts.reduce((total, count) => total + count, 0)
    || usage.reasoningTokens !== undefined && (!Number.isSafeInteger(usage.reasoningTokens)
      || usage.reasoningTokens < 0 || usage.reasoningTokens > usage.outputTokens)) {
    throw new Error('Invalid billing response')
  }
  return {
    uncachedInputTokens: usage.uncachedInputTokens,
    cacheReadTokens: usage.cacheReadTokens,
    cacheWriteTokens: usage.cacheWriteTokens,
    outputTokens: usage.outputTokens,
    ...usage.reasoningTokens === undefined ? {} : { reasoningTokens: usage.reasoningTokens },
    totalTokens: usage.totalTokens,
  }
}

export function billingSummary(value: unknown): BillingSummary {
  if (typeof value !== 'object' || value === null) throw new Error('Invalid billing response')
  const candidate = value as Record<string, unknown>
  if (candidate.state === 'empty') return { state: 'empty' }
  if (typeof candidate.turnCosts !== 'object' || candidate.turnCosts === null
    || Array.isArray(candidate.turnCosts)
    || !Object.entries(candidate.turnCosts).every(([turn, cost]) => (
      /^(0|[1-9]\d*)$/u.test(turn) && typeof cost === 'string'
    ))) throw new Error('Invalid billing response')
  const turnCosts = candidate.turnCosts as Record<string, string>
  if (candidate.modelCosts !== undefined && (typeof candidate.modelCosts !== 'object'
    || candidate.modelCosts === null || Array.isArray(candidate.modelCosts)
    || !Object.entries(candidate.modelCosts).every(([model, cost]) => model.length > 0
      && typeof cost === 'string' && cost.trim() !== '' && Number.isFinite(Number(cost)) && Number(cost) >= 0))) {
    throw new Error('Invalid billing response')
  }
  function validateToolUsage(value: unknown): void {
    if (typeof value !== 'object' || value === null
      || Array.isArray(value)) throw new Error('Invalid billing response')
    for (const [tool, raw] of Object.entries(value)) {
      if (!['deepseek-search', 'deepseek-fetch', 'web_search', 'web_fetch', 'web_research'].includes(tool)
        || typeof raw !== 'object' || raw === null || Array.isArray(raw)) throw new Error('Invalid billing response')
      const item = raw as Record<string, unknown>
      if (!Number.isSafeInteger(item.successfulRequests) || Number(item.successfulRequests) < 0
        || typeof item.totalCost !== 'string' || item.totalCost.trim() === ''
        || !Number.isFinite(Number(item.totalCost)) || Number(item.totalCost) < 0) throw new Error('Invalid billing response')
    }
  }
  if (candidate.toolUsage !== undefined) validateToolUsage(candidate.toolUsage)
  if (candidate.turnToolUsage !== undefined) {
    if (typeof candidate.turnToolUsage !== 'object' || candidate.turnToolUsage === null || Array.isArray(candidate.turnToolUsage)) throw new Error('Invalid billing response')
    for (const [turn, value] of Object.entries(candidate.turnToolUsage)) {
      if (!/^(0|[1-9]\d*)$/u.test(turn)) throw new Error('Invalid billing response')
      validateToolUsage(value)
    }
  }
  const turnUsages: Record<string, BilledTurnUsage> = {}
  if (candidate.turnUsages !== undefined) {
    if (typeof candidate.turnUsages !== 'object' || candidate.turnUsages === null
      || Array.isArray(candidate.turnUsages)) throw new Error('Invalid billing response')
    for (const [turn, value] of Object.entries(candidate.turnUsages)) {
      if (!/^(0|[1-9]\d*)$/u.test(turn)) throw new Error('Invalid billing response')
      turnUsages[turn] = billedUsage(value)
    }
  }
  const turnOptions: Record<string, TurnGenerationOptions> = {}
  if (candidate.turnOptions !== undefined) {
    if (typeof candidate.turnOptions !== 'object' || candidate.turnOptions === null || Array.isArray(candidate.turnOptions)) throw new Error('Invalid generation options')
    for (const [turn, raw] of Object.entries(candidate.turnOptions)) {
      if (!/^(0|[1-9]\d*)$/u.test(turn) || typeof raw !== 'object' || raw === null) throw new Error('Invalid generation options')
      const options = raw as TurnGenerationOptions
      const image = options.imageGeneration
      if (typeof options.model !== 'string' || image !== undefined && (image === null || !['1K', '2K', '4K'].includes(image.resolution)
        || !['auto', '1:1', '3:2', '2:3', '4:3', '3:4', '16:9', '9:16'].includes(image.aspectRatio))) throw new Error('Invalid generation options')
      if (options.reasoningEffort !== undefined && typeof options.reasoningEffort !== 'string') throw new Error('Invalid generation options')
      turnOptions[turn] = { model: options.model, ...options.reasoningEffort === undefined ? {} : { reasoningEffort: options.reasoningEffort }, ...image === undefined ? {} : { imageGeneration: { resolution: image.resolution, aspectRatio: image.aspectRatio } } }
    }
  }
  const usageFields = {
    ...candidate.turnToolUsage === undefined ? {} : { turnToolUsage: candidate.turnToolUsage as Record<string, BillingToolUsage> },
    ...candidate.modelCosts === undefined ? {} : { modelCosts: candidate.modelCosts as Record<string, string> },
    ...candidate.toolUsage === undefined ? {} : { toolUsage: candidate.toolUsage as BillingToolUsage },
    ...candidate.turnUsages === undefined ? {} : { turnUsages },
    ...candidate.turnOptions === undefined ? {} : { turnOptions },
    ...candidate.conversationUsage === undefined ? {} : { conversationUsage: billedUsage(candidate.conversationUsage) },
  }
  if (candidate.state === 'pending') {
    if (!Number.isSafeInteger(candidate.turn) || Number(candidate.turn) < 0
      || typeof candidate.active !== 'boolean'
      || typeof candidate.turnCost !== 'string'
      || typeof candidate.conversationCost !== 'string'
      || candidate.currency !== 'CNY') {
      throw new Error('Invalid billing response')
    }
    return {
      state: 'pending',
      turn: Number(candidate.turn),
      active: candidate.active,
      turnCost: candidate.turnCost,
      turnCosts,
      ...usageFields,
      conversationCost: candidate.conversationCost,
      currency: candidate.currency,
    }
  }
  if (candidate.state !== 'settled'
    || !Number.isSafeInteger(candidate.turn) || Number(candidate.turn) < 0
    || typeof candidate.turnCost !== 'string'
    || typeof candidate.conversationCost !== 'string'
    || candidate.currency !== 'CNY') {
    throw new Error('Invalid billing response')
  }
  return {
    state: 'settled',
    turn: Number(candidate.turn),
    turnCost: candidate.turnCost,
    turnCosts,
    ...usageFields,
    conversationCost: candidate.conversationCost,
    currency: candidate.currency,
  }
}

/** Reuse settled turn leaves so unrelated receipt polls do not repaint every footer. */
export function stableBillingSummary(next: BillingSummary, previous: BillingSummary | undefined): BillingSummary {
  if (next.state === 'empty' || previous === undefined || previous.state === 'empty') {
    return next.state === previous?.state ? previous : next
  }
  const usage = (a: BilledTurnUsage, b: BilledTurnUsage | undefined): BilledTurnUsage => b !== undefined
    && a.uncachedInputTokens === b.uncachedInputTokens && a.cacheReadTokens === b.cacheReadTokens
    && a.cacheWriteTokens === b.cacheWriteTokens && a.outputTokens === b.outputTokens
    && a.reasoningTokens === b.reasoningTokens ? b : a
  const options = (a: TurnGenerationOptions, b: TurnGenerationOptions | undefined): TurnGenerationOptions => b !== undefined
    && a.model === b.model && a.reasoningEffort === b.reasoningEffort
    && a.imageGeneration?.resolution === b.imageGeneration?.resolution
    && a.imageGeneration?.aspectRatio === b.imageGeneration?.aspectRatio ? b : a
  function record<Value>(a: Readonly<Record<string, Value>> | undefined, b: Readonly<Record<string, Value>> | undefined,
    reuse: (value: Value, old: Value | undefined) => Value): Readonly<Record<string, Value>> | undefined {
    if (a === undefined) return undefined
    const result = Object.fromEntries(Object.entries(a).map(([key, value]) => [key, reuse(value, b?.[key])]))
    return b !== undefined && Object.keys(result).length === Object.keys(b).length
      && Object.keys(result).every(key => result[key] === b[key]) ? b : result
  }
  const turnCosts = record(next.turnCosts, previous.turnCosts, value => value)!
  const modelCosts = record(next.modelCosts, previous.modelCosts, value => value)
  const toolUsage = record(next.toolUsage, previous.toolUsage, (value, old) => old !== undefined
    && value.successfulRequests === old.successfulRequests && value.totalCost === old.totalCost ? old : value)
  const turnToolUsage = record(next.turnToolUsage, previous.turnToolUsage, (value, old) =>
    old !== undefined && JSON.stringify(value) === JSON.stringify(old) ? old : value)
  const turnUsages = record(next.turnUsages, previous.turnUsages, usage)
  const turnOptions = record(next.turnOptions, previous.turnOptions, options)
  const conversationUsage = next.conversationUsage === undefined ? undefined : usage(next.conversationUsage, previous.conversationUsage)
  if (next.state === previous.state && next.turn === previous.turn && next.turnCost === previous.turnCost
    && next.conversationCost === previous.conversationCost && turnCosts === previous.turnCosts
    && modelCosts === previous.modelCosts
    && toolUsage === previous.toolUsage && turnToolUsage === previous.turnToolUsage
    && turnUsages === previous.turnUsages && turnOptions === previous.turnOptions
    && conversationUsage === previous.conversationUsage
    && (next.state !== 'pending' || previous.state === 'pending' && next.active === previous.active)) return previous
  return { ...next, turnCosts,
    ...turnToolUsage === undefined ? {} : { turnToolUsage },
    ...modelCosts === undefined ? {} : { modelCosts },
    ...toolUsage === undefined ? {} : { toolUsage },
    ...turnUsages === undefined ? {} : { turnUsages },
    ...turnOptions === undefined ? {} : { turnOptions },
    ...conversationUsage === undefined ? {} : { conversationUsage } }
}

/** One receipt reader per retained binding; only observed UI schedules reads. */
export class BillingSource implements ObservableSnapshot<BillingSummary | undefined> {
  private readonly store = createSnapshotStore<BillingSummary | undefined>(undefined)
  private readonly abort = new AbortController()
  private readonly url = typeof document === 'undefined' ? undefined : new URL('_wangh/billing', document.baseURI).href
  private readonly account = (globalThis as { __DSH_STORAGE_NAMESPACE__?: string }).__DSH_STORAGE_NAMESPACE__
  private timer: ReturnType<typeof setTimeout> | undefined
  private inFlight = false
  private dirty = false
  private active = false
  private failures = 0
  private pendingReads = 0
  private settlementReads = 0
  private dormant = false
  private subscribers = 0
  private readonly unsubscribe: () => void

  constructor(binding: Pick<SessionBinding, 'eventSource'>) {
    this.unsubscribe = binding.eventSource.subscribe(() => {
      const change = binding.eventSource.getSnapshot().change
      if (change.kind !== 'append') return
      let changed = false
      for (const { event } of change.entries) {
        if (event.type === 'turn/start') { this.active = true; this.settlementReads = 0; changed = true }
        if (event.type === 'turn/end') { this.active = false; this.settlementReads = 6; changed = true }
        if (event.type === 'step/end') changed = true
      }
      if (changed) this.wake()
    })
  }

  getSnapshot(): BillingSummary | undefined { return this.store.getSnapshot() }
  subscribe(listener: () => void): () => void {
    if (this.abort.signal.aborted) return () => {}
    const unsubscribe = this.store.subscribe(listener)
    this.subscribers += 1
    // A read in flight answers a returning viewer; events during it set `dirty` themselves.
    if (this.subscribers === 1 && !this.inFlight && ((globalThis as { __DSH_EMBEDDED__?: boolean }).__DSH_EMBEDDED__ === true
      || this.dormant || this.dirty)) this.wake()
    let subscribed = true
    return () => {
      if (!subscribed) return
      subscribed = false
      unsubscribe()
      this.subscribers -= 1
      if (this.subscribers === 0 && this.timer !== undefined) {
        clearTimeout(this.timer)
        this.timer = undefined
      }
    }
  }

  /** Cancel transport and delayed settlement reads with the retained binding. */
  dispose(): void {
    this.abort.abort()
    if (this.timer !== undefined) clearTimeout(this.timer)
    this.unsubscribe()
  }

  private wake(): void {
    if (this.abort.signal.aborted || this.url === undefined) return
    this.failures = 0
    this.pendingReads = 0
    this.dormant = false
    this.dirty = true
    if (this.timer !== undefined) clearTimeout(this.timer)
    this.timer = undefined
    if (this.subscribers > 0) void this.refresh()
  }

  private async refresh(): Promise<void> {
    if (this.inFlight || this.subscribers === 0 || this.abort.signal.aborted || this.url === undefined) return
    // A retained previous binding must never read the next chat's scoped path.
    if (new URL('_wangh/billing', document.baseURI).href !== this.url || (globalThis as { __DSH_STORAGE_NAMESPACE__?: string }).__DSH_STORAGE_NAMESPACE__ !== this.account) { this.dormant = true; return }
    this.inFlight = true
    this.dirty = false
    try {
      const response = await fetch(this.url, { credentials: 'same-origin', signal: this.abort.signal,
        headers: { Accept: 'application/json' } })
      if (!response.ok) throw new Error(`Billing request failed: ${response.status}`)
      const summary = billingSummary(await response.json())
      if (!this.abort.signal.aborted && new URL('_wangh/billing', document.baseURI).href === this.url
        && (globalThis as { __DSH_STORAGE_NAMESPACE__?: string }).__DSH_STORAGE_NAMESPACE__ === this.account) {
        const previous = this.store.getSnapshot()
        const next = stableBillingSummary(summary, previous)
        this.store.set(next)
        this.pendingReads = next === previous || summary.state === 'pending' && !summary.active ? this.pendingReads + 1 : 0
        if (!this.dirty && summary.state !== 'pending') this.settlementReads = 0
      }
      this.failures = 0
    } catch (error: unknown) {
      if (this.abort.signal.aborted) return
      this.failures += 1
      if (this.failures === 1) console.warn('Session billing refresh failed', error)
    } finally {
      this.inFlight = false
      const value = this.store.getSnapshot()
      if (this.subscribers > 0 && !this.abort.signal.aborted && (this.dirty || this.failures < 4 && (this.active || value?.state === 'pending' || this.failures > 0))) {
        // A terminal event can precede the authoritative ledger commit. Reuse
        // this scoped reader briefly; old history and unresolved receipts keep
        // their bounded-failure/backoff policy instead of continuously polling.
        const followSettlement = !this.dirty && this.failures === 0 && !this.active
          && value?.state === 'pending' && this.settlementReads > 0
        if (followSettlement) this.settlementReads -= 1
        this.timer = setTimeout(() => { this.timer = undefined; void this.refresh() }, this.dirty ? 0 : followSettlement ? 1000 : this.failures > 0 ? 3000 * 2 ** Math.min(this.failures - 1, 2)
          : Math.min(30000, 3000 * 2 ** Math.min(this.pendingReads, 4)))
      }
    }
  }
}

const costFormatter = new Intl.NumberFormat(undefined, { minimumFractionDigits: 0, maximumFractionDigits: 6 })
/** Format an authoritative decimal amount without applying a pricing multiplier. */
export function formatCost(raw: string): string | null {
  const amount = Number(raw)
  return Number.isFinite(amount) && amount >= 0 ? `¥${costFormatter.format(amount)}` : null
}
