/**
 * Pure folds for durable provider-reported token usage and context occupancy.
 */

import { z } from 'zod'
import { lastAssistantStreamChunk, type ProviderCost, type TokenUsage } from '@deepseek-ai/dsh-llm'
import type {} from '@deepseek-ai/dsh-llm-retry/types'
import type {} from '@deepseek-ai/dsh-compaction/types'
import { SessionSeq } from '@deepseek-ai/dsh-session'
import type { SessionEvent } from '@deepseek-ai/dsh-session'
import { canonicalHeader } from '@deepseek-ai/dsh-session-store'
import type { ProjectionDefinition } from '@deepseek-ai/dsh-session-projection'
import type { ContextPressureProjection, TokenUsageProjection } from './projection.ts'
import { foldSurfaceProjection } from './surface-projection.ts'
import { estimateToolsTokens } from './estimate.ts'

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

const projectionSchema = z.object({
  uncachedInputTokens: z.number().int().nonnegative(),
  outputTokens: z.number().int().nonnegative(),
  cacheReadTokens: z.number().int().nonnegative(),
  cacheWriteTokens: z.number().int().nonnegative(),
  reasoningTokens: z.number().int().nonnegative(),
  latestProviderCost: z.union([z.number(), z.string()]).optional(),
}).strict().transform(({ latestProviderCost, ...buckets }) => ({
  ...buckets,
  ...latestProviderCost === undefined ? {} : { latestProviderCost },
}))

/**
 * The token-usage unit's state schema — the one definition of the state
 * shape; the state type is inferred from it.
 */
const tokenUsageStateSchema = z.object({
  totals: projectionSchema,
  last: z.object({
    turn: z.number().int().nonnegative(),
    step: z.number().int().nonnegative(),
    buckets: projectionSchema,
  }).nullable(),
}).strict()

type TokenUsageState = z.infer<typeof tokenUsageStateSchema>

const pressureSchema: z.ZodType<ContextPressureProjection> = z.object({
  compacting: z.literal(true).optional(),
  lastCompaction: z.object({
    beforeTokens: z.number().int().nonnegative(),
    afterTokens: z.number().int().nonnegative(),
  }).strict().optional(),

  pressureTokens: z.number().int().nonnegative().optional(),
  projectedTokens: z.number().int().nonnegative().optional(),
  contextWindow: z.number().int().positive().optional(),
}).strict().transform(({ pressureTokens, projectedTokens, contextWindow, lastCompaction, compacting }) => ({
  ...compacting === undefined ? {} : { compacting },
  ...lastCompaction === undefined ? {} : { lastCompaction },
  ...pressureTokens === undefined ? {} : { pressureTokens },
  ...projectedTokens === undefined ? {} : { projectedTokens },
  ...contextWindow === undefined ? {} : { contextWindow },
}))

/** Prompt-side pressure of one request: input plus cache traffic, no output. */
const pressureFrom = (usage: TokenUsage): number =>
  usage.inputTokens + (usage.cacheReadTokens ?? 0) + (usage.cacheWriteTokens ?? 0)

/** The usage one durable Assistant settlement reports for its attempt, if any. */
function usageOf(event: SessionEvent): TokenUsage | undefined {
  if (event.type === 'assistant/message' && event.data.usage !== undefined) return event.data.usage
  if (event.type !== 'assistant/message' && event.type !== 'assistant/attempt') return undefined
  return lastAssistantStreamChunk(event.data.stream, 'usage')?.usage
}

/** The context-pressure state schema and source of its inferred type. */
const contextPressureStateSchema = z.object({
  lastCompaction: z.object({
    beforeTokens: z.number().int().nonnegative(),
    afterTokens: z.number().int().nonnegative(),
  }).strict().optional(),
  compaction: z.object({
    id: z.string(),
    beforeTokens: z.number().int().nonnegative(),
  }).strict().optional(),

  contextWindow: z.number().int().positive().optional(),
  pressureTokens: z.number().int().nonnegative().optional(),
  surfaceTokens: z.number().int().nonnegative(),
  toolsTokens: z.number().int().nonnegative(),
  nodes: z.array(z.object({
    seq: z.number().int().nonnegative().max(Number.MAX_SAFE_INTEGER).transform(SessionSeq),
    heuristicTokens: z.number().int().nonnegative(),
  }).strict()),
  sampledSurfaceTokens: z.number().int().nonnegative().optional(),
  claim: z.object({
    start: z.number().int().nonnegative().max(Number.MAX_SAFE_INTEGER).transform(SessionSeq),
    end: z.number().int().nonnegative().max(Number.MAX_SAFE_INTEGER).transform(SessionSeq),
  }).optional(),
}).strict()

/** Host fold state for provider pressure and surface adjustments. */
export type ContextPressureState = z.infer<typeof contextPressureStateSchema>

/** Occupancy after the signed surface movement since the last provider sample. */
function projectedPressure(state: ContextPressureState): number | undefined {
  if (state.pressureTokens === undefined) return undefined
  const current = state.surfaceTokens + state.toolsTokens
  if (state.sampledSurfaceTokens === undefined) return current
  return Math.max(0, state.pressureTokens + current - state.sampledSurfaceTokens)
}

/**
 * Token-meter's session projection unit.
 *
 * Each v2 Assistant settlement contributes the last usage sample embedded in
 * its stream. `llm/retry-started` closes the replacement slot so the retried
 * attempt adds to the total.
 */
export const tokenUsageProjectionDefinition = {
  key: 'tokenUsage',
  stateVersion: 3,
  stateSchema: tokenUsageStateSchema,
  init: () => ({ totals: zeroBuckets(), last: null }),
  apply: (state, event) => {
    if (event.type === 'llm/retry-started') {
      return state.last?.turn === event.data.turn && state.last.step === event.data.step
        ? { ...state, last: null }
        : state
    }
    if (event.type !== 'assistant/message' && event.type !== 'assistant/attempt') {
      return state
    }
    const sample = usageOf(event)
    if (sample === undefined) return state
    const { turn, step } = event.data
    const usage: TokenUsage = sample

    const buckets = bucketsFrom(usage)
    const previous = state.last !== null
      && state.last.turn === turn
      && state.last.step === step
      ? state.last.buckets
      : undefined
    const providerCost = providerCostFrom(usage)
    if (previous !== undefined && bucketsEqual(previous, buckets)) {
      if (providerCost === undefined || providerCost === state.totals.latestProviderCost) return state
      return { ...state, totals: { ...state.totals, latestProviderCost: providerCost } }
    }
    const totals = addReplacing(state.totals, previous, buckets)
    return {
      totals: providerCost === undefined ? totals : { ...totals, latestProviderCost: providerCost },
      last: { turn, step, buckets },
    }
  },
  wire: { viewSchema: projectionSchema, view: state => state.totals },
} satisfies ProjectionDefinition<'tokenUsage', TokenUsageState>

/**
 * Context occupancy calibrated by the latest request. A committed history
 * replacement invalidates that calibration and reprices retained content plus
 * tools until a new request reports usage. Pruning individual tool results and
 * updating system prompts keep their signed deltas. Billing is independent.
 */
export const contextPressureProjectionDefinition = {
  key: 'contextPressure',
  stateVersion: 8,
  stateSchema: contextPressureStateSchema,
  init: () => ({ surfaceTokens: 0, toolsTokens: 0, nodes: [] }),
  apply: (state, event) => {
    const fold = foldSurfaceProjection(state.nodes, state.claim, event)
    let next = state
    if (event.type === 'request/header') {
      const toolsTokens = estimateToolsTokens(canonicalHeader(event.data.header))
      if (toolsTokens !== next.toolsTokens) next = { ...next, toolsTokens }
    }
    if (event.type === 'user/message' && event.surfaceOp !== 'append' && next.sampledSurfaceTokens !== undefined) {
      const { sampledSurfaceTokens: _invalidated, ...current } = next
      next = current
    }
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
      const sampledSurfaceTokens = next.surfaceTokens + next.toolsTokens
      if (pressureTokens !== next.pressureTokens || next.sampledSurfaceTokens !== sampledSurfaceTokens) {
        next = { ...next, pressureTokens, sampledSurfaceTokens }
      }
    }
    if (fold.nodes !== state.nodes) {
      next = { ...next, nodes: fold.nodes, surfaceTokens: next.surfaceTokens + fold.deltaTokens }
    }
    if (event.type === 'compaction/start') {
      const beforeTokens = projectedPressure(next)
      if (beforeTokens !== undefined) next = { ...next, compaction: { id: event.data.compactionId, beforeTokens } }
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
  wire: {
    viewSchema: pressureSchema,
    view: (state) => {
      const { contextWindow, pressureTokens, lastCompaction, compaction } = state
      const projectedTokens = projectedPressure(state)
      return {
        ...compaction === undefined ? {} : { compacting: true as const },
        ...lastCompaction === undefined ? {} : { lastCompaction },
        ...contextWindow === undefined ? {} : { contextWindow },
        ...pressureTokens === undefined ? {} : { pressureTokens },
        ...projectedTokens === undefined ? {} : { projectedTokens },
      }
    },
    summary: false,
  },
} satisfies ProjectionDefinition<'contextPressure', ContextPressureState>
