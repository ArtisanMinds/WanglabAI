// Terminal outcomes retain the command's complete settlement diagnostics.

import { IconCompactOutlineRegular } from '@deepseek-ai/dsh-client-ui-primitives'
import type { ChatViewSlotProps, CommandRowOwnerProps } from '../contract/slots.ts'
import { CompactionItem } from './CompactionItem.tsx'
import { GenericCommandCard } from './GenericCommandCard.tsx'
import { CompactionProgress } from './CompactionProgress.tsx'
import { localizeCompactOutcome } from '../locale.ts'

interface CompactionCommandCardProps extends CommandRowOwnerProps {
  t: ChatViewSlotProps['t']
}

/** Render one manual compaction lifecycle without duplicating its checkpoint marker. */
export function CompactionCommandCard({ node, compaction, t }: CompactionCommandCardProps) {
  if (compaction !== undefined) {
    return (
      <CompactionItem
        node={compaction}
        title={t('message.compaction.commandTitle')}
        fallbackSummary={node.outcome?.text === undefined ? null : localizeCompactOutcome(node.outcome.text, t)}
        error={node.outcome?.kind === 'error'}
        t={t}
      />
    )
  }
  if (node.outcome !== null) {
    return (
      <GenericCommandCard
        node={node}
        t={t}
        title={t('message.compaction.commandTitle')}
        icon={<IconCompactOutlineRegular size={14} />}
      />
    )
  }
  return <CompactionProgress t={t} />
}
