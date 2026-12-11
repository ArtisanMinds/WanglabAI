// Terminal outcomes retain the command's complete settlement diagnostics.

import { IconCompactOutlineRegular } from '@deepseek-ai/dsh-client-ui-primitives/client'
import type { SessionSnapshot } from '@deepseek-ai/dsh-api-session-controller/client'
import type { ChatViewSlotProps, CommandRowOwnerProps } from '../contract/slots.ts'
import { CompactionItem, type CompactionRowInjected } from './CompactionItem.tsx'
import { GenericCommandCard } from './GenericCommandCard.tsx'
import { RunningStatus } from './RunningStatus.tsx'
import { localizeCompactOutcome } from '../locale.ts'

interface CompactionCommandCardProps extends CommandRowOwnerProps {
  openCompaction: CompactionRowInjected['openCompaction'] | undefined
  t: ChatViewSlotProps['t']
  serverClock?: SessionSnapshot['serverClock']
}

/** Render one manual compaction lifecycle without duplicating its checkpoint marker. */
export function CompactionCommandCard({ node, compaction, serverClock, openCompaction, t }: CompactionCommandCardProps) {
  if (compaction !== undefined) {
    return (
      <CompactionItem
        node={compaction}
        openCompaction={openCompaction}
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
  return <RunningStatus kind="compaction" startTime={node.time} serverClock={serverClock} t={t} />
}
