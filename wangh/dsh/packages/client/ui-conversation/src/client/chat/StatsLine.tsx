// Whole-conversation projections and confirmed billing share the compact composer footer.

import { memo, useEffect, useMemo } from 'react'
import type { ConversationSnapshot, UseProjection } from '@deepseek-ai/dsh-client-runtime/client'
import type { PropsStore, SnapshotSelectorHook } from '@deepseek-ai/dsh-client-ui-slots'
// Type-only: merges the sessionStats key into SessionProjectionMap for useProjection.
import type {} from '@deepseek-ai/dsh-session-stats/client'
import type { ContextPressureProjection, TokenUsageProjection } from '@deepseek-ai/dsh-token-meter/client'
import type { ComposerBarProps } from '../contract/slots.ts'
import type { BilledTurnUsage, BillingSummary } from '../contract/billing.ts'
import type { createBillingStore } from '../stores.ts'
import { assistantStepReading } from './turn-metrics.ts'
import { formatRunDuration } from './message-chrome.ts'
import {
  IconClockOutline16, IconDatabaseOutline16, IconReceiptOutline16, IconRefreshOutline16, Tooltip,
} from '@deepseek-ai/dsh-client-ui-primitives'
import css from './StatsLine.module.css'

interface WindowStats {
  turns: number
  steps: number
  /** Summed request wall time (step/start → assistant/message); 0 when no node carries timing. */
  llmMs: number
  /** Summed tool wall time (tool/call → tool/result); 0 when no pair is in-window. */
  toolMs: number
  /** Summed first-token latency over `ttftSteps`; 0 when no step records it. */
  ttftMs: number
  /** Steps carrying a recorded TTFT. */
  ttftSteps: number
  /** Summed decode wall time over steps that also report output tokens. */
  decodeMs: number
  /** Summed output tokens over the same decode-timed steps. */
  decodeTokens: number
}

/**
 * Fold assistant and tool-result nodes into window-scoped display totals —
 * the FALLBACK for assemblies without the `sessionStats` projection.
 *
 * Every displayed figure rides that durable whole-log projection (and token
 * accounting rides `tokenUsage`) because the window is paged and compaction
 * rewrites it; this fold answers "what is on screen" only when no projection
 * value is served. Its field names deliberately mirror the projection's so
 * the two swap wholesale.
 * @param nodes - snapshot nodes.
 * @returns fallback counts and summed wall times.
 */
export function deriveStats(nodes: ConversationSnapshot['nodes']): WindowStats {
  const turns = new Set<number>()
  let steps = 0
  let llmMs = 0
  let toolMs = 0
  let ttftMs = 0
  let ttftSteps = 0
  let decodeMs = 0
  let decodeTokens = 0
  for (const node of nodes) {
    if (node.kind === 'tool-result') {
      if (node.callTime !== null) toolMs += Math.max(0, node.time - node.callTime)
      continue
    }
    if (node.kind !== 'assistant') continue
    turns.add(node.turn)
    steps += 1
    if (node.timing !== undefined && node.timing.stepStartTime !== null) {
      llmMs += Math.max(0, node.timing.completedTime - node.timing.stepStartTime)
    }
    const reading = assistantStepReading(node)
    if (reading.ttftMs !== null) {
      ttftMs += reading.ttftMs
      ttftSteps += 1
    }
    if (reading.decodeMs !== null && reading.outputTokens !== null) {
      decodeMs += reading.decodeMs
      decodeTokens += reading.outputTokens
    }
  }
  return { turns: turns.size, steps, llmMs, toolMs, ttftMs, ttftSteps, decodeMs, decodeTokens }
}

/**
 * Compact token count: 517 / 12.2K / 517K / 1.2M (one decimal under three digits).
 * @param n - token count.
 * @returns display string.
 */
export function formatTokens(n: number): string {
  const scaled = (v: number): string =>
    v >= 100 ? String(Math.round(v)) : String(Math.round(v * 10) / 10)
  if (n < 1_000) return String(n)
  if (n < 1_000_000) return `${scaled(n / 1_000)}K`
  return `${scaled(n / 1_000_000)}M`
}

/**
 * Compact duration: 45.2s under a minute, 2m42s from there on.
 * @param ms - duration in milliseconds.
 * @returns display string.
 */
export function formatDuration(ms: number): string {
  const s = ms / 1_000
  if (s < 60) return `${Math.round(s * 10) / 10}s`
  const whole = Math.round(s)
  return `${Math.floor(whole / 60)}m${whole % 60}s`
}

/**
 * Cache-hit share of prompt-side input over the whole durable log.
 * @param usage - the session's token-usage projection value.
 * @returns rounded integer percent, or null when no input was billed.
 */
export function cacheHitPercent(usage: TokenUsageProjection | BilledTurnUsage): number | null {
  const denominator = billedInputTokens(usage)
  return denominator === 0
    ? null
    : Math.round(usage.cacheReadTokens / denominator * 100)
}

/**
 * Sum the three disjoint prompt-side billing buckets.
 * @param usage - the session's token-usage projection value.
 * @returns billed input tokens.
 */
export function billedInputTokens(usage: TokenUsageProjection | BilledTurnUsage): number {
  return usage.uncachedInputTokens + usage.cacheReadTokens + usage.cacheWriteTokens
}

interface ContextOccupancy {
  percent: number
  usedTokens: number
  contextWindow: number
}

/**
 * Approximate context occupancy, using the TUI's integer rounding and upper
 * clamp. The numerator is `projectedTokens` — the provider sample carried
 * forward over the surface's movement since — so compaction shows immediately
 * instead of waiting for the next request to report usage; it falls back to the
 * bare sample only for a log whose projection predates that field. Numerator
 * and capacity remain independent last-wins projection fields, so this is a
 * reference figure rather than an exact measurement of one request (see the
 * token-meter README).
 * @param pressure - the session's context-pressure projection value.
 * @returns occupancy with its numerator and denominator, or null until both values are known.
 */
export function contextOccupancy(
  pressure: ContextPressureProjection | undefined,
): ContextOccupancy | null {
  const usedTokens = pressure?.projectedTokens ?? pressure?.pressureTokens
  if (usedTokens === undefined || pressure?.contextWindow === undefined) return null
  return {
    percent: Math.min(100, Math.round(usedTokens / pressure.contextWindow * 100)),
    usedTokens,
    contextWindow: pressure.contextWindow,
  }
}

/** Props: the conversation-snapshot selector plus the projection read seat. */
export type StatsLineProps = {
  useSession: SnapshotSelectorHook<ConversationSnapshot>
  useProjection: UseProjection
  /** Optional Host-owned settled billing projection for embedded WangH sessions. */
  loadBilling?: ((signal: AbortSignal) => Promise<BillingSummary>) | undefined
  /** The owning dock's locale seat. */
  t: ComposerBarProps['t']
} & PropsStore<ReturnType<typeof createBillingStore>>

const costFormatter = new Intl.NumberFormat(undefined, {
  minimumFractionDigits: 2,
  maximumFractionDigits: 6,
})

/** Compact an authoritative decimal without turning a small non-zero charge into zero. */
export function formatCost(raw: string): string | null {
  const value = Number(raw)
  if (!Number.isFinite(value) || value < 0) return null
  if (value === 0) return '0.00'
  if (value < 0.000001) return value.toExponential(2)
  return costFormatter.format(value)
}

/**
 * Delay between retries while the Host settles a billing record.  Billing is
 * eventually consistent, so a fixed one-second poll multiplied by every open
 * conversation creates needless traffic.  The delay grows exponentially and
 * is capped to keep a still-pending row responsive.
 * @param attempt - zero-based retry number after the first request.
 */
export function billingRetryDelay(attempt: number): number {
  const retry = Math.max(0, Math.floor(Number.isFinite(attempt) ? attempt : 0))
  return Math.min(5_000, 1_000 * 2 ** Math.min(retry, 3))
}

export const StatsLine = memo(function StatsLine({
  useSession, useProjection, useStore, actions, loadBilling, t,
}: StatsLineProps) {
  const settledNodes = useSession(s => s.chat.legacy.nodes)
  const running = useSession(s => s.running)
  const blank = useSession(s => s.blank)
  const usage = useProjection('tokenUsage')
  const billing = useStore(state => state.summary)
  // Every figure rides the durable sessionStats projection, so paging and
  // compaction cannot change any of them; an assembly without the unit falls
  // back to the window-scoped fold wholesale (same field names), paid only
  // while no projection value is served.
  const projected = useProjection('sessionStats')
  const stats = useMemo(() => projected ?? deriveStats(settledNodes), [projected, settledNodes])
  const billingUsageVersion = usage === undefined
    ? ''
    : [
      usage.uncachedInputTokens,
      usage.cacheReadTokens,
      usage.cacheWriteTokens,
      usage.outputTokens,
      usage.reasoningTokens,
    ].join(':')
  useEffect(() => {
    if (loadBilling === undefined || (blank && !running)) {
      actions.reset()
      return
    }
    const abort = new AbortController()
    let timer: ReturnType<typeof setTimeout> | undefined
    let attempts = 0
    const refresh = async (): Promise<void> => {
      try {
        const next = await loadBilling(abort.signal)
        if (abort.signal.aborted) return
        actions.apply(next)
        attempts += 1
        if (next.state === 'pending') {
          timer = setTimeout(() => { void refresh() }, billingRetryDelay(attempts - 1))
        }
      } catch (error: unknown) {
        if (!abort.signal.aborted) console.error('Could not load WangH billing summary', error)
      }
    }
    void refresh()
    return () => {
      abort.abort()
      if (timer !== undefined) clearTimeout(timer)
    }
  }, [actions, billingUsageVersion, blank, loadBilling, running, stats.steps, stats.turns])
  const cost = billing === undefined || billing.state === 'empty' ? null : formatCost(billing.conversationCost)
  const billedUsage = loadBilling === undefined ? usage
    : billing?.state === 'empty' ? undefined : billing?.conversationUsage
  const options = billing === undefined || billing.state === 'empty' ? [] : Object.values(billing.turnOptions ?? {})
  const imageOnly = options.length > 0 && options.every(option => option.imageGeneration !== undefined)
  const cacheHit = billedUsage === undefined || imageOnly ? null : cacheHitPercent(billedUsage)
  if (stats.steps === 0 && cost === null) return null
  return <div className={css.summary} aria-label={t('stats.summary')}>
    <span>{t('stats.counts', { turns: stats.turns, steps: stats.steps })}</span>
    {billedUsage !== undefined && <span><IconDatabaseOutline16 />{t('stats.tokens', {
      input: formatTokens(billedInputTokens(billedUsage)), output: formatTokens(billedUsage.outputTokens),
    })}</span>}
    {cacheHit !== null && billedUsage !== undefined && <Tooltip label={t('stats.cacheDetail', {
      read: billedUsage.cacheReadTokens.toLocaleString(), write: billedUsage.cacheWriteTokens.toLocaleString(),
    })} side="top"><span tabIndex={0}><IconRefreshOutline16 />{t('stats.cacheHit', { percent: cacheHit })}</span></Tooltip>}
    <span><IconClockOutline16 />{t('stats.elapsed', { duration: formatRunDuration(stats.llmMs + stats.toolMs, t) })}</span>
    {cost !== null && <span><IconReceiptOutline16 />{t('stats.billing', { conversation: cost })}</span>}
  </div>
})
