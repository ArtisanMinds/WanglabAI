/**
 * Pure folds for durable provider-reported token usage and context occupancy.
 */

import { z } from 'zod'
import type { ProviderCost, TokenUsage } from '@deepseek-ai/dsh-llm'
import type { SessionEvent } from '@deepseek-ai/dsh-session'
import type { ProjectionDefinition } from '@deepseek-ai/dsh-session-projection'
import type { ContextPressureProjection, TokenUsageProjection } from './projection.ts'
import { foldSurfaceProjection } from './surface-projection.ts'
import type { ShadowPriceClaim } from './surface-projection.ts'

interface UsageSample {
  turn: number
  step: number
  buckets: TokenUsageProjection
}

interface TokenUsageState {
  totals: TokenUsageProjection
  last: UsageSample | null
}

const zeroBuckets = (): TokenUsageProjection => ({
  uncachedInputTokens: 0,
  outputTokens: 0,
  cacheReadTokens: 0,
  cacheWriteTokens: 0,
  reasoningTokens: 0,
})

const bucketsFrom = (usage: TokenUsage): TokenUsageProjection => ({
  uncachedInputTokens: usage.inputTokens,
  outputTokens: usage.outputTokens,
  cacheReadTokens: usage.cacheReadTokens ?? 0,
  cacheWriteTokens: usage.cacheWriteTokens ?? 0,
  reasoningTokens: usage.reasoningTokens ?? 0,
})

/**
 * Select the provider's most authoritative reported charge without changing
 * its representation. New API/provider adapters may expose more than one
 * compatible field; the precedence is intentional and mirrors settlement.
 */
const providerCostFrom = (usage: TokenUsage): ProviderCost | undefined =>
  usage.totalCost ?? usage.totalPrice ?? usage.cost

const bucketsEqual = (left: TokenUsageProjection, right: TokenUsageProjection): boolean =>
  left.uncachedInputTokens === right.uncachedInputTokens
  && left.outputTokens === right.outputTokens
  && left.cacheReadTokens === right.cacheReadTokens
  && left.cacheWriteTokens === right.cacheWriteTokens
  && left.reasoningTokens === right.reasoningTokens

const addReplacing = (
  totals: TokenUsageProjection,
  previous: TokenUsageProjection | undefined,
  next: TokenUsageProjection,
): TokenUsageProjection => ({
  ...totals,
  uncachedInputTokens: totals.uncachedInputTokens - (previous?.uncachedInputTokens ?? 0) + next.uncachedInputTokens,
  outputTokens: totals.outputTokens - (previous?.outputTokens ?? 0) + next.outputTokens,
  cacheReadTokens: totals.cacheReadTokens - (previous?.cacheReadTokens ?? 0) + next.cacheReadTokens,
  cacheWriteTokens: totals.cacheWriteTokens - (previous?.cacheWriteTokens ?? 0) + next.cacheWriteTokens,
  reasoningTokens: totals.reasoningTokens - (previous?.reasoningTokens ?? 0) + next.reasoningTokens,
})

// Old DSH gateways/checkpoints did not carry reasoningTokens. Accept that
// legacy wire value at the boundary and normalize it to the complete current
// projection so every consumer can rely on a five-bucket payload.
const projectionSchema = z.object({
  uncachedInputTokens: z.number().int().nonnegative(),
  outputTokens: z.number().int().nonnegative(),
  cacheReadTokens: z.number().int().nonnegative(),
  cacheWriteTokens: z.number().int().nonnegative(),
  reasoningTokens: z.number().int().nonnegative().optional(),
  latestProviderCost: z.union([z.number(), z.string()]).optional(),
}).strict().transform(value => ({
  ...value,
  reasoningTokens: value.reasoningTokens ?? 0,
})) as unknown as z.ZodType<TokenUsageProjection>

// Cast for the optional values: under exactOptionalPropertyTypes zod infers
// `number | undefined` where the interface declares absent-or-number fields.
const pressureSchema = z.object({
  pressureTokens: z.number().int().nonnegative().optional(),
  projectedTokens: z.number().int().nonnegative().optional(),
  contextWindow: z.number().int().positive().optional(),
  lastCompaction: z.object({
    beforeTokens: z.number().int().nonnegative(),
    afterTokens: z.number().int().nonnegative(),
  }).strict().optional(),
}).strict() as unknown as z.ZodType<ContextPressureProjection>

/** Prompt-side pressure of one request: input plus cache traffic, no output. */
const pressureFrom = (usage: TokenUsage): number =>
  usage.inputTokens + (usage.cacheReadTokens ?? 0) + (usage.cacheWriteTokens ?? 0)

/** The usage a chunk or finalized message reports for its step, if any. */
const usageOf = (event: SessionEvent): TokenUsage | undefined =>
  event.type === 'assistant/chunk' && event.data.chunk.type === 'usage'
    ? event.data.chunk.usage
    : event.type === 'assistant/message'
      ? event.data.usage
      : undefined

/**
 * Context-occupancy state: the two independent last-wins records plus the
 * O(1) running surface total needed to carry the newest sample forward.
 */
interface ContextPressureState {
  contextWindow?: number
  pressureTokens?: number
  /** Running heuristic total over the current surface ({@link foldSurfaceProjection}). */
  surfaceTokens: number
  /** {@link surfaceTokens} at the newest usage sample; absent until one lands. */
  sampledSurfaceTokens?: number
  /** Shadow price armed by the immediately preceding metering event. */
  claim?: ShadowPriceClaim
  compaction?: { id: SessionEvent<'compaction/start'>['data']['compactionId']; beforeTokens: number }
  lastCompaction?: { beforeTokens: number; afterTokens: number }
}

function projectedPressure(state: ContextPressureState): number | undefined {
  if (state.pressureTokens === undefined || state.sampledSurfaceTokens === undefined) return undefined
  return Math.max(0, state.pressureTokens + state.surfaceTokens - state.sampledSurfaceTokens)
}

/**
 * Token-meter's session projection unit.
 *
 * Usage chunks provide an early sample that survives a later request failure;
 * an assistant message provides the final sample for the same turn/step. A
 * repeated sample replaces that step's earlier value instead of double
 * counting it. The single `last` slot relies on the session-log invariant
 * that usage reports for one turn/step are adjacent: once a later step begins,
 * a legal log never reports usage for an earlier step again.
 */
export const tokenUsageProjectionDefinition:
ProjectionDefinition<'tokenUsage', TokenUsageState> = {
  key: 'tokenUsage',
  schema: projectionSchema,
  init: () => ({ totals: zeroBuckets(), last: null }),
  apply: (state, event) => {
    let turn: number
    let step: number
    let usage: TokenUsage
    if (event.type === 'assistant/chunk' && event.data.chunk.type === 'usage') {
      ;({ turn, step } = event.data)
      usage = event.data.chunk.usage
    } else if (event.type === 'assistant/message' && event.data.usage !== undefined) {
      ;({ turn, step, usage } = event.data)
    } else {
      return state
    }

    const buckets = bucketsFrom(usage)
    const providerCost = providerCostFrom(usage)
    const previous = state.last !== null
      && state.last.turn === turn
      && state.last.step === step
      ? state.last.buckets
      : undefined
    // A duplicate token sample is normally a no-op, but a provider may attach
    // its final charge only to the trailing assistant/message. Preserve that
    // explicit value even when the token buckets are unchanged.
    if (previous !== undefined && bucketsEqual(previous, buckets)) {
      if (providerCost === undefined || providerCost === state.totals.latestProviderCost) return state
      return {
        ...state,
        totals: { ...state.totals, latestProviderCost: providerCost },
      }
    }

    const nextTotals = addReplacing(state.totals, previous, buckets)
    if (providerCost !== undefined) nextTotals.latestProviderCost = providerCost

    return {
      totals: nextTotals,
      last: { turn, step, buckets },
    }
  },
  view: state => state.totals,
  // The internal state now carries the latest provider cost. Invalidating old
  // cache rows makes replay rebuild the complete cost-aware projection safely.
  stateVersion: 3,
}

/**
 * Token-meter's context-occupancy projection unit.
 *
 * Independent last-wins slots: the newest usage sample supplies the provider
 * numerator, the newest `request/context` record the denominator. Both are
 * whole values, so replay order alone decides the result and no cross-field
 * consistency is claimed — the pair is explicitly not one atomic request
 * observation (see {@link ContextPressureProjection}).
 *
 * `pressureTokens` is prompt-side only, so it holds still while a turn streams
 * and steps forward once the next request reports its usage. Because nothing
 * but a request reports usage, it also cannot see a compaction: the fold
 * therefore carries a running surface total alongside it and publishes
 * `projectedTokens` — the sample plus the surface's signed movement since it
 * was taken — so occupancy answers for the next request rather than the last
 * one. The total rides {@link foldSurfaceProjection}, so the state stays O(1)
 * and a replacement shrinks it by its logged shadow price. A replacement
 * without a claim preserves the previous total. A usage sample is stamped
 * BEFORE the same event joins the surface, so an `assistant/message` anchors
 * against the surface its own request saw.
 */
export const contextPressureProjectionDefinition:
ProjectionDefinition<'contextPressure', ContextPressureState> = {
  key: 'contextPressure',
  schema: pressureSchema,
  init: () => ({ surfaceTokens: 0 }),
  apply: (state, event) => {
    const fold = foldSurfaceProjection(state.claim, event)
    let next = state
    if (event.type === 'request/context') {
      const contextWindow = event.data.contextWindow
      if (contextWindow !== state.contextWindow) {
        if (contextWindow !== undefined) {
          next = { ...next, contextWindow }
        } else {
          const { contextWindow: _removed, ...withoutContextWindow } = next
          next = withoutContextWindow
        }
      }
    }
    const usage = usageOf(event)
    if (usage !== undefined) {
      const pressureTokens = pressureFrom(usage)
      if (pressureTokens !== next.pressureTokens || next.sampledSurfaceTokens !== next.surfaceTokens) {
        next = { ...next, pressureTokens, sampledSurfaceTokens: next.surfaceTokens }
      }
    }
    if (fold.deltaTokens !== 0) {
      next = { ...next, surfaceTokens: next.surfaceTokens + fold.deltaTokens }
    }
    if (event.type === 'compaction/start') {
      const beforeTokens = projectedPressure(next)
      if (beforeTokens !== undefined) {
        next = { ...next, compaction: { id: event.data.compactionId, beforeTokens } }
      }
    } else if (event.type === 'compaction/end' && next.compaction?.id === event.data.compactionId) {
      const { compaction, ...settled } = next
      const afterTokens = projectedPressure(next)
      next = event.data.error === undefined && afterTokens !== undefined
        ? { ...settled, lastCompaction: { beforeTokens: compaction.beforeTokens, afterTokens } }
        : settled
    }
    // A defined fold.claim is always freshly built, so presence decides claim
    // bookkeeping: no claim before or after this event leaves `next` as is.
    if (state.claim === undefined && fold.claim === undefined) return next
    const { claim: _expired, ...withoutClaim } = next
    return fold.claim === undefined ? withoutClaim : { ...withoutClaim, claim: fold.claim }
  },
  view: (state) => {
    const { contextWindow, pressureTokens, lastCompaction } = state
    const projectedTokens = projectedPressure(state)
    return {
      ...contextWindow === undefined ? {} : { contextWindow },
      ...pressureTokens === undefined ? {} : { pressureTokens },
      ...projectedTokens === undefined ? {} : { projectedTokens },
      ...lastCompaction === undefined ? {} : { lastCompaction },
    }
  },
  stateVersion: 5,
}
