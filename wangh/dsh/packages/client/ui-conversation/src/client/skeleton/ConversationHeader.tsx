/** Resident conversation navigation and Session-specific header content. */
import clsx from 'clsx'
import { dshEmbedded } from '@deepseek-ai/dsh-client-connection/embed'
import type { ConversationHeaderProps } from '../contract/slots.ts'
import { conversationPhase } from '../contract/snapshot.ts'
import css from './ConversationRoot.module.css'

/**
 * Keeps standalone navigation, embedded Session view tabs, and subagent navigation reachable.
 * @param props - Optional Session sources and authorized header slots.
 * @returns Standalone header chrome or the embedded Session's compact navigation.
 */
export function ConversationHeader({ sessionId, useSession, useConversation, renderSlot }: ConversationHeaderProps) {
  const session = useSession(s => s)
  const conversation = useConversation(s => s)
  const blank = session === undefined || conversation === undefined
    || (session.blank && conversationPhase(session, conversation) === 'blank')
  const embedded = dshEmbedded()
  if (embedded && blank && !session?.subagent) return null
  return (
    <header
      className={clsx(
        css.header, embedded && css.headerEmbedded, blank && css.headerBlank,
        sessionId === undefined && css.headerSessionless,
      )}
      data-window-drag={embedded ? undefined : ''}
    >
      {!embedded && (
        <div className={css.headerLeading} data-conversation-header-leading="">
          {renderSlot('conversation.header.leading', {})}
        </div>
      )}
      {sessionId === undefined
        ? <div className={css.titleRow} />
        : renderSlot('conversation.session.header', { hideChrome: blank })}
    </header>
  )
}
