import type { ContextPressureProjection } from '@deepseek-ai/dsh-token-meter/client'

/** Context usage rendered by conversation and Chat status surfaces. */
export interface ContextOccupancy {
  percent: number
  usedTokens: number
  contextWindow: number
}

/**
 * Resolve bounded display occupancy from independently updated pressure fields.
 * @param pressure - latest token-meter projection.
 * @returns occupancy, or null until a valid numerator and capacity are known.
 */
export function contextOccupancy(
  pressure: ContextPressureProjection | undefined,
): ContextOccupancy | null {
  const usedTokens = pressure?.projectedTokens ?? pressure?.pressureTokens
  const contextWindow = pressure?.contextWindow
  if (usedTokens === undefined || !Number.isFinite(usedTokens) || usedTokens < 0
    || contextWindow === undefined || !Number.isFinite(contextWindow) || contextWindow <= 0) return null
  return {
    // Match dsh-context's one-decimal reading without changing the provider anchor.
    percent: Math.min(100, Math.round(usedTokens / contextWindow * 1000) / 10),
    usedTokens,
    contextWindow,
  }
}
