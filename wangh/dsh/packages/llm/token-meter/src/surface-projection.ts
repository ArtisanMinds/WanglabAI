/**
 * The context-pressure projection's positional surface-token fold.
 * Retained node identities and fixed prices allow replacements to remove
 * their current range exactly, including logs with incorrect or absent
 * shadow prices. Message bodies and replaced nodes are not retained.
 *
 * @module @deepseek-ai/dsh-token-meter/surface-projection
 */

import { isSurfaceEvent, SessionSeq } from '@deepseek-ai/dsh-session'
import type { SessionEvent } from '@deepseek-ai/dsh-session'
// Type-only: the `compaction/*` SessionEventMap merges (shadow-price events).
import type {} from '@deepseek-ai/dsh-compaction'
import { commitSurfaceTokens, planSurfaceTokens } from './surface-fold.ts'
import type { MeterSurfaceNode } from './surface-fold.ts'

type SurfaceNodePrice = Pick<MeterSurfaceNode, 'seq' | 'heuristicTokens'>

/**
 * The range an adjacent metering event declares for its replacement.
 */
export interface ShadowPriceClaim {
  /** Declared inclusive first surface-node seq of the priced range. */
  start: SessionSeq
  /** Declared inclusive last surface-node seq of the priced range. */
  end: SessionSeq
}

/** One event's effect on a running surface-token total. */
export interface SurfaceTokensFold {
  /** Compact retained surface after this event; the input is never mutated. */
  readonly nodes: SurfaceNodePrice[]
  /** Signed change in the surface total; 0 for events off the surface. */
  readonly deltaTokens: number
  /** Claim to carry into the next event; undefined when none survives. */
  readonly claim: ShadowPriceClaim | undefined
}

/**
 * Fold one committed event onto the retained surface prices.
 *
 * A shadow-price event arms a claim; any other event expires it, and a
 * surface `replace` consumes the claim naming its exact range — the
 * producers append the metering event and the replacement synchronously
 * adjacent, so a surviving claim always prices the very next event.
 * Replacements use current retained prices rather than the declared count.
 * An armed claim for another range fails because adjacent events contradict
 * each other; a replacement without a claim still uses its actual range.
 * @param nodes - retained node identities and fixed prices before this event.
 * @param claim - the claim armed by the immediately preceding event, if any.
 * @param event - the next committed session event.
 * @returns the retained prices, signed token delta, and next claim.
 * @throws when a replacement arrives with an armed claim for a different
 *   range — the metering event was adjacent, so this is a live producer's
 *   shadow-price contract violation, not historical data, and must fail
 *   loud rather than let the total drift.
 */
export function foldSurfaceProjection(
  nodes: SurfaceNodePrice[],
  claim: ShadowPriceClaim | undefined,
  event: SessionEvent,
): SurfaceTokensFold {
  if (event.type === 'compaction/summary' || event.type === 'compaction/prune') {
    const { shadowedRange } = event.data
    return {
      nodes,
      deltaTokens: 0,
      claim: {
        start: SessionSeq(shadowedRange.start),
        end: SessionSeq(shadowedRange.end),
      },
    }
  }
  if (!isSurfaceEvent(event)) return { nodes, deltaTokens: 0, claim: undefined }
  const op = event.surfaceOp
  if (op !== 'append' && claim !== undefined && (claim.start !== op.startSeq || claim.end !== op.endSeq)) {
    throw new Error(
      `token surface: replace at seq ${event.seq} over range ${op.startSeq}-${op.endSeq} has no adjacent shadow price`
      + ` (armed claim covers ${claim.start}-${claim.end})`,
    )
  }
  const plan = planSurfaceTokens(nodes, event)
  const next = [...nodes]
  commitSurfaceTokens(next, {
    ...plan,
    node: { seq: event.seq, heuristicTokens: plan.tokens },
  })
  return { nodes: next, deltaTokens: plan.deltaTokens, claim: undefined }
}
