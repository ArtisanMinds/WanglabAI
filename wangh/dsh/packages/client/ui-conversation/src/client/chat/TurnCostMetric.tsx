import { memo } from 'react'
import type { PropsLocale, SnapshotSelectorHook } from '@deepseek-ai/dsh-client-ui-slots'
import type { BillingStoreState } from '../stores.ts'
import { formatCost } from './StatsLine.tsx'

/** Props read by the turn-cost renderer from its owner, store, and locale shares. */
interface TurnCostMetricProps {
  turn: number
  useStore: SnapshotSelectorHook<BillingStoreState>
  t: PropsLocale<'conversation'>['t']
}

/** Render the authoritative New API charge recorded for one completed turn. */
export const TurnCostMetric = memo(function TurnCostMetric({ turn, useStore, t }: TurnCostMetricProps) {
  const raw = useStore(state => state.turnCosts[String(turn)])
  const cost = raw === undefined ? null : formatCost(raw)
  return cost === null ? null : t('message.cost', { cost })
})
