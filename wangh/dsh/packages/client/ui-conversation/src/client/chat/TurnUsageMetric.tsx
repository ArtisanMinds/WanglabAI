import { memo } from 'react'
import type { PropsLocale, PropsRuntime, PropsStore } from '@deepseek-ai/dsh-client-ui-slots'
import type { createBillingStore } from '../stores.ts'
import { formatCost } from './StatsLine.tsx'
import { TurnUsagePanel } from './TurnUsagePanel.tsx'
import css from './stat-dialog.module.css'

/** Props supplied by the usage slot, shared billing store, and locale. */
type TurnUsageMetricProps = Pick<PropsRuntime<'conversation.chat.turnUsage'>, 'turn' | 'usage'>
  & PropsStore<ReturnType<typeof createBillingStore>>
  & PropsLocale<'conversation'>

/** Existing usage popover enriched by complete, session-scoped New API receipts. */
export const TurnUsageMetric = memo(function TurnUsageMetric({ turn, usage: native, useStore, t }: TurnUsageMetricProps) {
  const raw = useStore(state => state.turnCosts[String(turn)])
  const receipt = useStore(state => state.turnUsages[String(turn)])
  const options = useStore(state => state.turnOptions[String(turn)])
  const pending = useStore(state => state.summary?.state === 'pending' && state.summary.turn === turn)
  const cost = raw === undefined ? null : formatCost(raw)
  const complete = receipt !== undefined && (native === undefined || (
    receipt.totalTokens - receipt.outputTokens >= native.totalTokens - native.outputTokens
    && receipt.outputTokens >= native.outputTokens
  ))
  const usage = complete ? {
    ...receipt,
    ...(native?.routes === undefined ? {} : { routes: native.routes }),
    // Native reasoning is complete only when no auxiliary output was added.
    ...(native?.reasoningTokens !== undefined && receipt.outputTokens === native.outputTokens
      ? { reasoningTokens: native.reasoningTokens } : {}),
  } : native
  return <TurnUsagePanel usage={usage} options={options} t={t} cost={<div className={css.cost}>
    <span>{t('message.turnUsage.cost')}</span>
    <span>{cost ?? t(pending ? 'message.turnUsage.settling' : 'message.turnUsage.unavailable')}</span>
  </div>} />
})
