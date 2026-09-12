// MessageItem: simple chat nodes — user and consumed-steering bubbles
// (right-aligned, with clock, copy, and user-message editing; branch lives under
// assistant answers), pending steering (copy only), context injection,
// compaction marker, retry disclosure, and unknown-surface JSON rows.

import { memo, useEffect, useMemo, useState } from 'react'
import type { ReactNode } from 'react'
import type {
  ModelRetryNode, TurnErrorNode, UserMessageNode,
} from '@deepseek-ai/dsh-client-runtime/client'
import { classifyLinkPath, JsonBlock, LinkIcon, MessageText, StateDot } from '@deepseek-ai/dsh-client-ui-primitives'
import type { ChatNodeOwnerProps, ChatNodeViewProps, ChatViewSlotProps } from '../contract/slots.ts'
import { ReferenceIcon } from '../reference/ReferenceIcon.tsx'
import { CompactionItem } from './CompactionItem.tsx'
import { ContextInjectionRow } from './ContextInjectionRow.tsx'
import { MessageIconActions } from './MessageIconActions.tsx'
import css from './MessageItem.module.css'

type UserImage = Extract<UserMessageNode['content'][number], { type: 'image' }>

function contentParts(content: readonly unknown[]): {
  text: string
  images: { attachment: UserImage['attachment'] }[]
  rest: unknown[]
} {
  const texts: string[] = []
  const images: { attachment: UserImage['attachment'] }[] = []
  const rest: unknown[] = []
  for (const block of content) {
    const b = block as { type?: string; text?: string; attachment?: unknown }
    if (b.type === 'text' && typeof b.text === 'string') texts.push(b.text)
    else if (b.type === 'image' && b.attachment !== undefined) {
      images.push({ attachment: (b as UserImage).attachment })
    }
    else rest.push(block)
  }
  return { text: texts.join(''), images, rest }
}

function retrySeconds(milliseconds: number): number {
  return Math.max(1, Math.ceil(milliseconds / 1_000))
}

interface RetryCountdown {
  deadline: number
  seconds: number
}

function ModelRetryItem({ node, active, t }: {
  node: ModelRetryNode
  active: boolean
  t: ChatViewSlotProps['t']
}) {
  // Anchor the host-scheduled delay to this browser's first render of the
  // retry node. Host event time and Date.now() may belong to different clocks.
  const deadline = useMemo(() => Date.now() + node.delayMs, [node.delayMs, node.seq])
  const scheduledSeconds = retrySeconds(node.delayMs)
  const maximum = node.mode === 'normal' ? node.maxRetries : '∞'
  const [countdown, setCountdown] = useState<RetryCountdown>(() => ({
    deadline,
    seconds: retrySeconds(deadline - Date.now()),
  }))
  const remainingSeconds = countdown.deadline === deadline
    ? countdown.seconds
    : retrySeconds(deadline - Date.now())

  useEffect(() => {
    if (!active) return
    const updateCountdown = (): number => {
      const next = retrySeconds(deadline - Date.now())
      setCountdown(current => (
        current.deadline === deadline && current.seconds === next
          ? current
          : { deadline, seconds: next }
      ))
      return next
    }
    if (updateCountdown() === 1) return
    const timer = window.setInterval(() => {
      if (updateCountdown() === 1) window.clearInterval(timer)
    }, 250)
    return () => { window.clearInterval(timer) }
  }, [active, deadline])

  const label = active
    ? t('message.retry.active')
    : node.retryState === 'cancelled'
      ? t('message.retry.cancelled')
      : node.retryState === 'started'
        ? t('message.retry.started')
        : t('message.retry.scheduled')
  const seconds = active ? remainingSeconds : scheduledSeconds

  return (
    <details className={css.retryRow} data-active={active || undefined}>
      <summary className={css.retrySummary}>
        <span className={css.retryText} role="status">
          {t('message.retry.status', { label, retry: node.retry, maximum, seconds })}
        </span>
      </summary>
      <div className={css.retryDetails}>
        <div>
          <span className={css.retryDetailLabel}>{t('message.retry.delay')}</span>
          {Math.round(node.delayMs)}ms
        </div>
        <div>
          <span className={css.retryDetailLabel}>{t('message.retry.failure')}</span>
          {node.failure.message}
        </div>
      </div>
    </details>
  )
}

/** Persistent, turn-positioned feedback for a terminal failure. */
function TurnErrorItem({ node, t }: {
  node: TurnErrorNode
  t: ChatViewSlotProps['t']
}) {
  return (
    <div className={css.turnErrorRow} role="status">
      <StateDot state="error" className={css.turnErrorDot} />
      <div className={css.turnErrorCopy}>
        <span className={css.turnErrorTitle}>{t('message.turnError')}</span>
        <span className={css.turnErrorMessage}>{node.message}</span>
      </div>
      {node.code !== undefined && <code className={css.turnErrorCode}>{node.code}</code>}
    </div>
  )
}

/** Persistent, turn-positioned notice for a turn ended at the output-token cap. */
function TurnMaxTokensItem({ t }: {
  t: ChatViewSlotProps['t']
}) {
  return (
    <div className={css.turnErrorRow} role="status">
      <StateDot state="warning" className={css.turnErrorDot} />
      <div className={css.turnErrorCopy}>
        <span className={css.maxTokensTitle}>{t('message.maxTokens')}</span>
        <span className={css.turnErrorMessage}>{t('message.maxTokens.hint')}</span>
      </div>
    </div>
  )
}

/** Separate the composer's leading file references without rewriting logged text. */
function splitUserAttachments(text: string, sessionLabels: readonly string[]) {
  const paths: string[] = []
  let offset = 0
  for (;;) {
    const mention = /^@(?:"([^"\n]+)"|([^\s"]+))(?:\r?\n|$)/u.exec(text.slice(offset))
    const path = mention?.[1] ?? mention?.[2]
    if (mention === null || path === undefined || path.endsWith('/')
      || path.includes('dsh-session:')
      || sessionLabels.some(label => path === label || mention[0].startsWith(`@${label}`))) break
    paths.push(path)
    offset += mention[0].length
  }
  return { text: text.slice(offset), references: text.slice(0, offset), paths }
}

function attachmentName(path: string): string {
  const name = path.split(/[\\/]/u).at(-1) ?? path
  return /^\/api\/v1\/files\/[^/]+\/content\//u.test(path)
    ? new URLSearchParams(`name=${name.replaceAll('+', '%2B')}`).get('name') ?? name
    : name
}

/** Decorate inline references while preserving their position in the message. */
function projectUserText(
  text: string,
  sessionLabels: readonly string[],
  openFile: ChatNodeOwnerProps['openFile'] | undefined,
  t: ChatViewSlotProps['t'],
): ReactNode {
  const ranges: { start: number; end: number; label: string; kind: 'session' | 'plain' }[] = []
  for (const rawLabel of [...new Set(sessionLabels)].sort((a, b) => b.length - a.length)) {
    const label = `@${rawLabel}`
    let start = text.indexOf(label)
    while (start >= 0) {
      ranges.push({ start, end: start + label.length, label, kind: 'session' })
      start = text.indexOf(label, start + label.length)
    }
  }
  const re = /(^|\s)(\/[\w-]+|@"[^"\n]+"|@[^\s]+)/gu
  let m: RegExpExecArray | null
  while ((m = re.exec(text)) !== null) {
    const tokenStart = m.index + (m[1]?.length ?? 0)
    const rawLabel = m[2] ?? ''
    const label = rawLabel.startsWith('@"')
      ? rawLabel
      : rawLabel.replace(/[.,;:!?，。；：！？]+$/gu, '')
    if (label.length <= 1) continue
    ranges.push({ start: tokenStart, end: tokenStart + label.length, label, kind: 'plain' })
  }
  ranges.sort((a, b) => a.start - b.start
    || (a.kind === b.kind ? b.end - a.end : a.kind === 'session' ? -1 : 1))
  const parts: ReactNode[] = []
  let cursor = 0
  for (const range of ranges) {
    if (range.start < cursor) continue
    const { start: tokenStart, end, label, kind } = range
    if (tokenStart > cursor) parts.push(<MessageText key={cursor} text={text.slice(cursor, tokenStart)} />)
    const referenceKind = kind === 'session'
      ? 'session'
      : label.startsWith('@')
        ? label.endsWith('/') ? 'folder' : 'file'
        : undefined
    const displayLabel = referenceKind === undefined
      ? label
      : referenceKind === 'session'
        ? label.slice(1)
        : label.slice(1).replace(/^"|"$/gu, '').split(/[\\/]/u).filter(Boolean).at(-1) ?? label.slice(1)
    const path = label.slice(1).replace(/^"|"$/gu, '')
    const content = <>
      {referenceKind === 'file'
        ? <LinkIcon kind={classifyLinkPath(path)} size={16} className={css.refIcon} />
        : referenceKind !== undefined && <ReferenceIcon kind={referenceKind} size={16} className={css.refIcon} />}
      <span className={css.refLabel}>{displayLabel}</span>
    </>
    parts.push((referenceKind === 'file' || referenceKind === 'folder') && openFile !== undefined
      ? <button
        key={tokenStart}
        type="button"
        className={css.refChip}
        data-ref-chip={referenceKind}
        title={path}
        aria-label={t('file.openNamed', { name: displayLabel })}
        onClick={() => { openFile(path) }}
      >{content}</button>
      : <span key={tokenStart} className={css.refChip} data-ref-chip={referenceKind ?? 'skill'} title={label}>
        {content}
      </span>)
    cursor = end
  }
  if (parts.length === 0) return <MessageText text={text} />
  if (cursor < text.length) parts.push(<MessageText key={cursor} text={text.slice(cursor)} />)
  return <>{parts}</>
}

/** Right-aligned bubble shared by user and steering rows. */
function UserStyleBubble({
  content, renderMessageImages, openFile, actions, pending = false, referenceLabels = [], t,
}: {
  content: readonly unknown[]
  renderMessageImages: ChatNodeOwnerProps['renderMessageImages']
  openFile?: ChatNodeOwnerProps['openFile']
  /** Optional IconActions (or similar) below the bubble; receives the joined text. */
  actions?: (text: string) => ReactNode
  /** Whether this is the Host-authoritative pre-admission steering projection. */
  pending?: boolean
  /** Exact session mention labels associated by the adjacent recall node. */
  referenceLabels?: readonly string[]
  t: ChatViewSlotProps['t']
}): ReactNode {
  const { text, images, rest } = contentParts(content)
  const message = splitUserAttachments(text, referenceLabels)
  const truncated = (total: number): string => t('json.truncated', { total })
  const showBubble = message.text !== '' || rest.length > 0
  return (
    <div className={css.userRow} data-pending-steering={pending || undefined} data-time-hover-root>
      <div className={css.userStack}>
        {renderMessageImages({ images, align: 'end' })}
        {message.paths.length > 0 && <ul className={css.attachments}>
          {message.paths.map((path, index) => {
            const name = attachmentName(path)
            const label = <>
              <LinkIcon kind={classifyLinkPath(path)} size={16} className={css.refIcon} />
              <span className={css.refLabel}>{name}</span>
            </>
            return <li key={`${index}:${path}`}>
              {openFile === undefined
                ? <span className={css.attachment} data-ref-chip="file" title={path}>{label}</span>
                : <button
                  type="button"
                  className={css.attachment}
                  data-ref-chip="file"
                  title={path}
                  aria-label={t('file.openNamed', { name })}
                  onClick={() => { openFile(path) }}
                >{label}</button>}
            </li>
          })}
        </ul>}
        {showBubble && <div className={css.bubble}>
          {projectUserText(message.text, referenceLabels, openFile, t)}
          {rest.map((block, i) => <JsonBlock key={i} label={t('message.extraBlock')} payload={block} truncatedLabel={truncated} />)}
        </div>}
        {referenceLabels.length > 0 && (
          <div className={css.referenceSummary}>
            {t('message.referenceSummary', { labels: referenceLabels.join(t('message.referenceSeparator')) })}
          </div>
        )}
      </div>
      {actions?.(text)}
    </div>
  )
}

/**
 * Render one Host-authoritative pending steering item with the same visual
 * language as its eventual durable transcript node.
 * @param props - Pending message content and conversation translator.
 * @returns the pending steering bubble.
 */
export function PendingSteeringBubble({ content, renderMessageImages, t }: {
  content: readonly unknown[]
  renderMessageImages: ChatNodeOwnerProps['renderMessageImages']
  t: ChatViewSlotProps['t']
}): ReactNode {
  return (
    <UserStyleBubble
      content={content}
      renderMessageImages={renderMessageImages}
      pending
      t={t}
      actions={text => (
        <MessageIconActions
          text={text}
          clock="start"
          className={css.actions}
          t={t}
        />
      )}
    />
  )
}

/** User and admitted-steering keyed Chat renderer. */
export const UserMessageNodeView = memo(function UserMessageNodeView({
  node, renderMessageImages, openFile, editMessage, useSession, t,
}: ChatNodeViewProps<'user' | 'steering'>) {
  const data = node.data
  const running = useSession(snapshot => snapshot.running)
  const latestTurn = useSession(snapshot => snapshot.chat.timeline.turnOrder.at(-1))
  const [editing, setEditing] = useState<{ text: string; references: string } | null>(null)
  const [editPending, setEditPending] = useState(false)
  const [editError, setEditError] = useState<string | null>(null)
  const editable = data.kind === 'user' && Number.isInteger(data.seq) && data.seq >= 0
    && (node.location.kind === 'turn' || node.location.kind === 'step') && node.location.turn.turn === latestTurn
    && data.content.every(block => block.type === 'text' || block.type === 'image') ? data : undefined
  if (editing !== null && editable !== undefined && editMessage !== undefined) {
    const attachments = data.content.filter(block => block.type === 'image')
    if (editPending) return (
      <div data-message-replacing>
        <UserStyleBubble
          content={[...attachments, { type: 'text', text: editing.references + editing.text }]}
          renderMessageImages={renderMessageImages} openFile={openFile} pending t={t}
        />
        <div className={css.editProgress} role="status" aria-live="polite">
          <StateDot state="ongoing" />{t('message.sending')}
        </div>
      </div>
    )
    return (
      <div className={css.userRow}>
        {(attachments.length > 0 || editing.references !== '') && <UserStyleBubble
          content={[...attachments, { type: 'text', text: editing.references }]}
          renderMessageImages={renderMessageImages} openFile={openFile} t={t}
        />}
        <form className={css.messageEditor} onSubmit={(event) => {
          event.preventDefault()
          if (editPending || running || (!editing.text.trim() && attachments.length === 0 && !editing.references)) return
          setEditPending(true)
          setEditError(null)
          void editMessage({
            ...editable,
            content: [...attachments, { type: 'text', text: editing.references + editing.text }],
          }).then(() => { setEditing(null) }).catch((error: unknown) => {
            setEditError(error instanceof Error ? error.message : t('message.editFailed'))
          }).finally(() => { setEditPending(false) })
        }}>
          <textarea
            aria-label={t('message.edit')}
            autoFocus
            value={editing.text}
            rows={Math.min(12, Math.max(3, editing.text.split('\n').length))}
            disabled={editPending}
            onChange={(event) => { setEditing({ ...editing, text: event.target.value }) }}
            onKeyDown={(event) => {
              if (event.key === 'Escape' && !editPending) { event.preventDefault(); setEditing(null) }
              if (event.key === 'Enter' && (event.ctrlKey || event.metaKey) && !event.nativeEvent.isComposing) {
                event.preventDefault()
                event.currentTarget.form?.requestSubmit()
              }
            }}
          />
          {editError !== null && <div className={css.editError} role="alert">{editError}</div>}
          <div className={css.editActions}>
            <button type="button" disabled={editPending} onClick={() => { setEditing(null) }}>
              {t('message.cancelEdit')}
            </button>
            <button type="submit" disabled={editPending || running || (!editing.text.trim() && attachments.length === 0 && !editing.references)}>
              {t('message.send')}
            </button>
          </div>
        </form>
      </div>
    )
  }
  return (
    <UserStyleBubble
      content={data.content}
      renderMessageImages={renderMessageImages}
      openFile={openFile}
      {...data.referenceLabels === undefined ? {} : { referenceLabels: data.referenceLabels }}
      t={t}
      actions={text => (
        <MessageIconActions
          text={text}
          time={data.time}
          clock="start"
          className={css.actions}
          onEdit={editable === undefined || editMessage === undefined ? undefined : () => {
            const { text: draft, references } = splitUserAttachments(text, data.referenceLabels ?? [])
            setEditError(null)
            setEditing({ text: draft, references })
          }}
          editPending={editPending || running}
          t={t}
        />
      )}
    />
  )
})

/** Injected-context keyed Chat renderer. */
export const ContextMessageNodeView = memo(function ContextMessageNodeView({ node, t }: ChatNodeViewProps<'context'>) {
  const data = node.data
  return (
    <ContextInjectionRow
      content={data.content}
      source={data.source}
      provenance={data.provenance}
      form={data.form}
      t={t}
    />
  )
})

/** Automatic compaction keyed Chat renderer. */
export const CompactionNodeView = memo(function CompactionNodeView({ node, t }: ChatNodeViewProps<'compaction'>) {
  return <CompactionItem node={node.data} t={t} />
})

/** Correlated retry-chain keyed Chat renderer. */
export const RetryNodeView = memo(function RetryNodeView({ node, t }: ChatNodeViewProps<'model-retry'>) {
  const data = node.data
  return <ModelRetryItem node={data.current} active={data.current.retryState === 'scheduled'} t={t} />
})

/** Terminal turn-error keyed Chat renderer. */
export const TurnErrorNodeView = memo(function TurnErrorNodeView({ node, t }: ChatNodeViewProps<'turn-error'>) {
  return <TurnErrorItem node={node.data} t={t} />
})

/** Max-tokens turn-end notice keyed Chat renderer. */
export const TurnMaxTokensNodeView = memo(function TurnMaxTokensNodeView({ t }: ChatNodeViewProps<'turn-max-tokens'>) {
  return <TurnMaxTokensItem t={t} />
})

/** Explicit unknown-surface keyed Chat renderer. */
export const UnknownNodeView = memo(function UnknownNodeView({ node, t }: ChatNodeViewProps<'unknown'>) {
  const data = node.data
  return (
    <div className={css.contextRow}>
      <JsonBlock
        label={t('message.unknownSurface', { type: data.type })}
        payload={data.data}
        truncatedLabel={total => t('json.truncated', { total })}
      />
    </div>
  )
})
