/**
 * Heuristic composition of the retained surface, sharing positional prices
 * with context pressure. Replaced message bodies are never retained.
 */

import { z } from 'zod'
import { SessionSeq } from '@deepseek-ai/dsh-session'
import { canonicalHeader } from '@deepseek-ai/dsh-session-store'
import type { ProjectionDefinition } from '@deepseek-ai/dsh-session-projection'
// Type-only: the `compaction/*` SessionEventMap merges (shadow-price events).
import type {} from '@deepseek-ai/dsh-compaction'
import { estimateToolsTokens } from './estimate.ts'
import { foldSurfaceProjection } from './surface-projection.ts'
// Type-only: the client projection key and value declaration.
import type {} from './projection.ts'

const tokenCount = z.number().int().nonnegative()
const sessionSeq = z.number().int().nonnegative().max(Number.MAX_SAFE_INTEGER).transform(SessionSeq)

const breakdownSchema = z.object({
  systemTokens: tokenCount,
  toolsTokens: tokenCount,
  messageTokens: tokenCount,
}).strict()

/** One surviving `system/message` node and its heuristic price. */
const systemNodeSchema = z.object({
  seq: sessionSeq,
  tokens: tokenCount,
}).strict()

/** Range declared by the event preceding a replacement. */
const claimSchema = z.object({ start: sessionSeq, end: sessionSeq }).strict()

/** Plain-JSON checkpoint: surviving system prices, the surface total, and an armed claim. */
const contextBreakdownStateSchema = z.object({
  systems: z.array(systemNodeSchema),
  nodes: z.array(z.object({ seq: sessionSeq, heuristicTokens: tokenCount }).strict()),
  surfaceTokens: tokenCount,
  claim: claimSchema.optional(),
  breakdown: breakdownSchema,
}).strict()
type ContextBreakdownState = z.infer<typeof contextBreakdownStateSchema>
type SystemNode = ContextBreakdownState['systems'][number]

/** The system prompts and surface total after one surface event. */
interface SurfaceTotals {
  readonly systems: SystemNode[]
  readonly surfaceTokens: number
}

/** Publish totals, keeping the previous breakdown object when its figures are unchanged. */
function withTotals(state: ContextBreakdownState, totals: SurfaceTotals): ContextBreakdownState {
  const surfaceTokens = Math.max(0, totals.surfaceTokens)
  const systemTokens = totals.systems.reduce((sum, system) => sum + system.tokens, 0)
  const messageTokens = Math.max(0, surfaceTokens - systemTokens)
  const breakdown = systemTokens === state.breakdown.systemTokens && messageTokens === state.breakdown.messageTokens
    ? state.breakdown
    : { systemTokens, toolsTokens: state.breakdown.toolsTokens, messageTokens }
  return { ...state, systems: totals.systems, surfaceTokens, breakdown }
}

/** Composition from current positional prices, independent of historical shadow counts. */
export const contextBreakdownProjectionDefinition = {
  key: 'contextBreakdown',
  stateVersion: 8,
  stateSchema: contextBreakdownStateSchema,
  init: (): ContextBreakdownState => ({
    systems: [],
    nodes: [],
    surfaceTokens: 0,
    breakdown: { systemTokens: 0, toolsTokens: 0, messageTokens: 0 },
  }),
  apply: (state, event) => {
    const fold = foldSurfaceProjection(state.nodes, state.claim, event)
    let next = state
    if (fold.nodes !== state.nodes) {
      let systems = state.systems
      if (event.surfaceOp !== 'append') {
        const surviving = new Set(fold.nodes.map(node => node.seq))
        systems = systems.filter(node => surviving.has(node.seq))
      }
      if (event.type === 'system/message') {
        const node = fold.nodes.find(node => node.seq === event.seq)!
        systems = [...systems, { seq: node.seq, tokens: node.heuristicTokens }]
      }
      next = withTotals({ ...next, nodes: fold.nodes }, {
        systems, surfaceTokens: state.surfaceTokens + fold.deltaTokens,
      })
    }
    if (event.type === 'request/header') {
      const toolsTokens = estimateToolsTokens(canonicalHeader(event.data.header))
      if (toolsTokens !== next.breakdown.toolsTokens) {
        next = { ...next, breakdown: { ...next.breakdown, toolsTokens } }
      }
    }
    if (state.claim === undefined && fold.claim === undefined) return next
    const { claim: _expired, ...withoutClaim } = next
    return fold.claim === undefined ? withoutClaim : { ...withoutClaim, claim: fold.claim }
  },
  wire: {
    viewSchema: breakdownSchema,
    view: state => state.breakdown,
    summary: false,
  },
} satisfies ProjectionDefinition<'contextBreakdown', ContextBreakdownState>
