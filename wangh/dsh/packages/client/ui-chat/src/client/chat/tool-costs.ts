/** Shared retrieval totals for the turn and conversation usage dialogs. */
import type { BillingToolUsage } from '@deepseek-ai/dsh-client-ui-conversation/client'
import type { ChatViewSlotProps } from '../contract/slots.ts'
import { formatCost } from '../billing.ts'

/**
 * Group Search and Fetch for display without changing their separate receipts.
 * @param usage - settled receipts for the selected turn or conversation.
 * @param t - chat locale seat.
 * @returns only groups with successful calls.
 */
export function toolCostRows(usage: BillingToolUsage | undefined, t: ChatViewSlotProps['t']) {
  const groups = [
    { tool: 'web', name: t('message.tool.webSearch'), ids: ['deepseek-search', 'deepseek-fetch', 'web_search', 'web_fetch'] as const },
    { tool: 'web_research', name: t('message.tool.professionalSearch'), ids: ['web_research'] as const },
  ]
  return groups.flatMap(group => {
    let count = 0
    let total = 0
    for (const id of group.ids) {
      count += usage?.[id]?.successfulRequests ?? 0
      total += Number(usage?.[id]?.totalCost ?? 0)
    }
    const cost = formatCost(String(total))
    return count === 0 || cost === null ? [] : [{ tool: group.tool, name: group.name,
      value: cost }]
  })
}
