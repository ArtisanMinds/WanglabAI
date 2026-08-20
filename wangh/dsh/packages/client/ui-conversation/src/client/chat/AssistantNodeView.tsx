import { memo, useMemo } from 'react'
import { WangHMark } from '@deepseek-ai/dsh-client-ui-primitives'
import type { ChatNodeViewProps, TurnTailOwnerProps } from '../contract/slots.ts'
import { AssistantMarkdown } from './AssistantMarkdown.tsx'
import css from './AssistantNodeView.module.css'

/** Streaming, settled, and interrupted Assistant states share one keyed renderer instance. */
export const AssistantNodeView = memo(function AssistantNodeView({
  node, useTurnData, openFile, renderMessageImages, fileMentions, t,
}: ChatNodeViewProps<'assistant-step'>) {
  const data = node.data
  const turn = node.location.kind === 'turn' || node.location.kind === 'step'
    ? node.location.turn
    : undefined
  const tail = useTurnData('turn-tail')
  const owner = useMemo<TurnTailOwnerProps | undefined>(() => {
    if (turn?.status !== 'closed' || data.finalNode === undefined) return undefined
    if (tail?.closing?.finalNode.seq !== data.finalNode.seq) return undefined
    return { turn, seq: data.finalNode.seq, openFile }
  }, [data.finalNode, openFile, tail, turn])
  const mentions = useMemo(
    () => owner === undefined ? undefined : fileMentions(owner),
    [fileMentions, owner],
  )
  const provenance = data.finalNode?.provenance
  return (
    <div className={css.row} data-assistant-model={provenance?.model}>
      <WangHMark
        size={24}
        className={css.mark}
        provider={provenance?.provider}
        model={provenance?.model}
      />
      <div className={css.content}>
        <AssistantMarkdown
          blocks={data.blocks}
          streaming={data.status === 'running'}
          interrupted={data.status === 'interrupted'}
          renderMessageImages={renderMessageImages}
          mentions={mentions}
          t={t}
        />
      </div>
    </div>
  )
})
