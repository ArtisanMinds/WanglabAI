import { memo } from 'react'
import type { PropsLocale, PropsRuntime } from '@deepseek-ai/dsh-client-ui-slots'
import { formatCost } from '../billing.ts'
import { TurnUsagePanel } from './TurnUsagePanel.tsx'
import css from './stat-dialog.module.css'

/** Reuse the native usage dialog with the current turn's settled receipts. */
export const TurnUsageMetric = memo(function TurnUsageMetric({ turn, usage: native, useBilling, t }:
  PropsRuntime<'conversation.chat.turnUsage'> & PropsLocale<'chat'>) {
  const raw = useBilling(summary => summary?.state === 'empty' ? undefined : summary?.turnCosts[String(turn)])
  const receipt = useBilling(summary => summary?.state === 'empty' ? undefined : summary?.turnUsages?.[String(turn)])
  const options = useBilling(summary => summary?.state === 'empty' ? undefined : summary?.turnOptions?.[String(turn)])
  const pending = useBilling(summary => summary?.state === 'pending' && summary.turn === turn)
  if (native === undefined && raw === undefined && receipt === undefined && options === undefined && !pending) return null
  const cost = raw === undefined ? null : formatCost(raw)
  const usage = receipt !== undefined ? {
    ...receipt,
    ...(native?.routes === undefined ? {} : { routes: native.routes }),
  } : native
  return <TurnUsagePanel usage={usage} options={options} t={t} cost={<div className={css.cost}>
    <span>{t('message.turnUsage.cost')}</span>
    <span>{cost ?? t(pending ? 'message.turnUsage.settling' : 'message.turnUsage.unavailable')}</span>
  </div>} />
})
