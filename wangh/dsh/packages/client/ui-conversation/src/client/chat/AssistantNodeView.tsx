import { memo, useMemo } from 'react'
import type { ChatNodeViewProps, TurnTailOwnerProps } from '../contract/slots.ts'
import { AssistantMarkdown } from './AssistantMarkdown.tsx'
import css from './AssistantNodeView.module.css'

/** Streaming, settled, and interrupted Assistant states share one keyed renderer instance. */
export const AssistantNodeView = memo(function AssistantNodeView({
  node, useTurnData, useDisplayPreferences, openFile, renderMessageImages, previewImage, fileMentions, hideReasoning, t,
}: ChatNodeViewProps<'assistant-step'>) {
  const data = node.data
  const displayPreferences = useDisplayPreferences(value => value)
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
    <div
      className={css.root}
      data-assistant-model={provenance?.model}
    >
      <AssistantMarkdown
        blocks={hideReasoning ? data.blocks.filter(block => block.kind !== 'reasoning') : data.blocks}
        streaming={data.status === 'running'}
        interrupted={data.status === 'interrupted'}
        renderMessageImages={renderMessageImages}
        previewImage={previewImage}
        openFile={openFile}
        mentions={mentions}
        displayPreferences={displayPreferences}
        t={t}
      />
    </div>
  )
})
