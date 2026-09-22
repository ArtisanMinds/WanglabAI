import { memo } from 'react'
import type { PropsRenderSlots } from '@deepseek-ai/dsh-client-ui-slots'
import type { ChatNodeViewProps, TurnTailOwnerProps } from '../contract/slots.ts'
import { MessageIconActions } from './MessageIconActions.tsx'
import { TurnTimePanel } from './TurnUsagePanel.tsx'
import { assistantText } from './turn-assistant.ts'
import { assistantClipboardHtml } from '../message-copy.ts'
import css from './TurnTailNodeView.module.css'

type TurnTailNodeViewProps = ChatNodeViewProps<'turn-tail'>
  & PropsRenderSlots<
    'conversation.chat.turnTail' | 'conversation.chat.assistant-actions' | 'conversation.chat.turnUsage'
  >

/** Turn-local actions and feature tail over the Location index, independent of Assistant placement. */
export const TurnTailNodeView = memo(function TurnTailNodeView({
  node, openFile, forkAt, renderSlot, renderSlotChain, t, useSession,
}: TurnTailNodeViewProps) {
  const data = node.data
  const hasLaterChatNode = useSession(snapshot =>
    snapshot.chat.locations.getTurn(data.turn).at(-1) !== node.key)
  const isLatestTurn = useSession(snapshot => snapshot.chat.timeline.turnOrder.at(-1) === data.turn)
  const turn = node.location.kind === 'turn' || node.location.kind === 'step'
    ? node.location.turn
    : undefined
  if (turn === undefined) return null
  const closing = data.closing
  const owner: TurnTailOwnerProps = { turn, seq: closing?.finalNode.seq ?? data.seq, openFile }
  const tail = renderSlotChain('conversation.chat.turnTail', owner)
  const runMs = turn.start === undefined || turn.end === undefined
    ? undefined
    : Math.max(0, turn.end.time - turn.start.time)
  const metrics = <>
    {renderSlot('conversation.chat.turnUsage', { turn: data.turn, usage: data.tokenUsage })}
    {runMs !== undefined && <TurnTimePanel runMs={runMs} ttftMs={data.ttftMs}
      tokensPerSecond={data.tokensPerSecond} toolUsage={data.toolUsage} t={t} />}
  </>
  if (closing === null) return <div className={css.root} data-turn-tail={data.turn}>
    {tail}<div className={css.actions}>{metrics}</div>
  </div>
  // Interruption-frozen partials carry no messageId, so they address no
  // durable message and contribute no per-message actions.
  const messageId = closing.finalNode.messageId
  const assistantActions = messageId === undefined
    ? null
    : renderSlot('conversation.chat.assistant-actions', { messageId })
  return (
    <div className={css.root} data-turn-tail={data.turn} data-actions-reveal={isLatestTurn ? 'always' : 'hover'}>
      {tail}
      <MessageIconActions
        text={assistantText(closing.blocks)}
        copyHtml={anchor => assistantClipboardHtml(anchor, closing.finalNode.seq)}
        time={closing.time}
        usageAction={metrics}
        clock="end"
        onBranch={forkAt === undefined ? undefined : () => { forkAt(closing.finalNode.seq) }}
        branchUnavailable={data.branchUnavailable || hasLaterChatNode}
        className={css.actions}
        extraActions={assistantActions}
        t={t}
      />
    </div>
  )
})
