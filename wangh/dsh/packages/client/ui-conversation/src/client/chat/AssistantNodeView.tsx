import { memo, useCallback, useMemo } from 'react'
import type { ChatNodeViewProps, TurnTailOwnerProps } from '../contract/slots.ts'
import { AssistantMarkdown } from './AssistantMarkdown.tsx'
import css from './AssistantNodeView.module.css'

/** Streaming, settled, and interrupted Assistant states share one keyed renderer instance. */
export const AssistantNodeView = memo(function AssistantNodeView({
  node, sessionId, useTurnData, useDisplayPreferences, setCodeWrap, saveAssistantText, openFile, renderMessageImages, previewImage, fileMentions, hideReasoning, t,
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
  const saveText = useCallback(async (blockIndex: number, beforeText: string, text: string) => {
    if (saveAssistantText === undefined || data.finalNode === undefined) return
    await saveAssistantText(sessionId, data.finalNode.seq, blockIndex, beforeText, text)
  }, [data.finalNode, saveAssistantText, sessionId])
  return (
    <div
      className={css.root}
      data-assistant-model={provenance?.model}
      data-assistant-seq={data.finalNode?.seq}
    >
      <AssistantMarkdown
        blocks={data.blocks}
        hideReasoning={hideReasoning}
        onTextChange={turn?.status === 'closed' && data.finalNode !== undefined && saveAssistantText !== undefined ? saveText : undefined}
        streaming={data.status === 'running'}
        interrupted={data.status === 'interrupted'}
        renderMessageImages={renderMessageImages}
        previewImage={previewImage}
        openFile={openFile}
        mentions={mentions}
        displayPreferences={displayPreferences}
        onCodeWrapChange={setCodeWrap}
        t={t}
      />
    </div>
  )
})
