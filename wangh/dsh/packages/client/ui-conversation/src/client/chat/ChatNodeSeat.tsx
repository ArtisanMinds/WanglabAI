import { memo, useMemo } from 'react'
import { IconChevronDownOutline14, JsonBlock } from '@deepseek-ai/dsh-client-ui-primitives'
import type { ChatNodeOwnerProps, ChatViewSlotProps } from '../contract/slots.ts'
import type { ChatNode } from '../contract/chat-nodes.ts'
import css from './ChatView.module.css'
import processCss from './TurnProcessNodeView.module.css'

interface ChatNodeSeatProps extends ChatNodeOwnerProps {
  readonly nodeKey: string
  readonly useSession: ChatViewSlotProps['useSession']
  readonly renderSlot: ChatViewSlotProps['renderSlot']
  readonly t: ChatViewSlotProps['t']
  readonly compactTranscript: boolean
  readonly useStore: ChatViewSlotProps['useStore']
  readonly actions: ChatViewSlotProps['actions']
}

type RoutedChatNodeOwner = {
  [Kind in ChatNode['kind']]: ChatNodeOwnerProps & { readonly node: ChatNode<Kind> }
}[ChatNode['kind']]

/** Subscribe and dispatch one stable Context key without observing sibling Nodes. */
export const ChatNodeSeat = memo(function ChatNodeSeat({
  nodeKey, selectedCallId, cwd, openFile, inspectCall, forkAt, editMessage,
  renderMessageImages, previewImage, fileMentions, useSession, renderSlot, t,
  compactTranscript, useStore, actions,
}: ChatNodeSeatProps) {
  const node = useSession(snapshot => snapshot.chat.nodes.get(nodeKey))
  const routedNode = node as ChatNode | undefined
  const tail = useSession(snapshot => {
    const location = snapshot.chat.nodes.get(nodeKey)?.location
    return location?.kind === 'step' || location?.kind === 'turn' ? location.turn.data.get('turn-tail') : undefined
  })
  const incomplete = useSession(snapshot => snapshot.hasMore)
  const opened = useStore(state => tail !== undefined && state.turnProcessOpen?.[String(tail.turn)] === tail.seq)
  const foldable = compactTranscript && !incomplete && tail?.processStep !== undefined && tail.closing !== null
  const answer = routedNode?.kind === 'assistant-step' && tail?.closing?.step === routedNode.data.step
  const controller = foldable && routedNode?.kind === 'assistant-step' && routedNode.data.step === tail.processStep
  const member = foldable && (routedNode?.kind === 'tool-call' || (routedNode?.kind === 'assistant-step' && !answer))
  const hideReasoning = foldable && answer && !opened
    && tail?.closing?.blocks.some(block => block.kind === 'text' && block.text.trim() !== '') === true
  const owner = useMemo<ChatNodeOwnerProps | null>(() => node === undefined
    ? null
    : {
      selectedCallId,
      cwd,
      openFile,
      inspectCall,
      forkAt,
      editMessage,
      renderMessageImages,
      previewImage,
      fileMentions,
      hideReasoning,
    }, [
    node, selectedCallId, cwd, openFile, inspectCall, forkAt, editMessage, renderMessageImages, previewImage, fileMentions, hideReasoning,
  ])
  if (routedNode === undefined || owner === null) return null
  // Runtime dispatch owns the correlation: every Node's discriminant is the
  // keyed-slot entry passed alongside that same Node. TypeScript does not
  // distribute an object containing a union into a union of objects itself.
  const routedOwner = { ...owner, node: routedNode } as RoutedChatNodeOwner
  return (
    <div
      className={css.flowItem}
      data-chat-anchor-key={routedNode.key}
      data-chat-flow-key={routedNode.key}
      data-chat-flow-kind={routedNode.kind}
      hidden={member && !opened && !controller}
    >
      {controller && tail !== undefined && <button type="button" className={processCss.root}
        data-open={opened || undefined} data-turn-process={tail.turn} aria-expanded={opened}
        onClick={() => { actions.setTurnProcessOpen(tail.turn, opened ? null : tail.seq) }}>
        <span className={processCss.label}>{t('message.turnProcess.summary', { messages: tail.processMessages ?? 0, tools: tail.toolUsage?.calls ?? 0 })}</span>
        <IconChevronDownOutline14 className={processCss.chevron} />
      </button>}
      {(!member || opened) && renderSlot('conversation.chat.node', routedOwner, {
        entryKey: routedNode.kind,
        hookContext: nodeKey,
        fallback: (
          <JsonBlock
            label={t('message.unknownSurface', { type: routedNode.kind })}
            payload={routedNode.data}
            truncatedLabel={total => t('json.truncated', { total })}
          />
        ),
      })}
    </div>
  )
})
