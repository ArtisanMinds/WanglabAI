import { Fragment, memo, useEffect, useMemo, useState } from 'react'
import type { ReactNode } from 'react'
import type { PendingSubmission } from '@deepseek-ai/dsh-api-session-controller/client'
import { displayFailure, modelFailureKind } from '@deepseek-ai/dsh-util-values/src/model-failure.ts'
import type { MessageImageSource } from '@deepseek-ai/dsh-client-ui-conversation/client'
import { fileExtension, FileTypeIcon, fileSizeText, JsonBlock, projectUserText, StateDot, TextShimmer } from '@deepseek-ai/dsh-client-ui-primitives'
import type { ChatNodeOwnerProps, ChatNodeViewProps, ChatViewSlotProps } from '../contract/slots.ts'
import type { ModelRetryNode, TurnErrorNode, UserMessageNode } from '../contract/snapshot.ts'
import { RunningStatus } from './RunningStatus.tsx'
import { CompactionItem } from './CompactionItem.tsx'
import { ContextInjectionRow } from './ContextInjectionRow.tsx'
import { MessageIconActions } from './MessageIconActions.tsx'
import css from './MessageItem.module.css'

type UserImage = Extract<UserMessageNode['content'][number], { type: 'image' }>
type UserFile = Extract<UserMessageNode['content'][number], { type: 'file' }>
type PresentedAttachment =
  | { readonly type: 'image'; readonly image: MessageImageSource }
  | { readonly type: 'file'; readonly file: UserFile['attachment']; readonly name: string }

function workspaceFilePath(block: unknown, previous: unknown): string | undefined {
  const text = (block as { type?: string; text?: unknown } | null)
  const file = (previous as { type?: string; attachment?: { name?: string } } | null)
  if (text?.type !== 'text' || typeof text.text !== 'string' || (file?.type !== 'file' && file?.type !== 'image')
    || typeof file.attachment?.name !== 'string') return undefined
  const match = /^\n<wangh-workspace-file>([^\n]*)<\/wangh-workspace-file>\n$/.exec(text.text)
  const context = match?.[1]
  if (context === undefined) return undefined
  try {
    const value = JSON.parse(context) as { name?: unknown; path?: unknown }
    return value !== null && value.name === file.attachment.name && typeof value.path === 'string'
      && Object.keys(value).length === 2 ? value.path : undefined
  } catch { return undefined }
}

/** Recognize only the host's standalone context block adjacent to its attachment. */
export function isWorkspaceFileContext(block: unknown, previous: unknown): boolean {
  return workspaceFilePath(block, previous) !== undefined
}

/**
 * Recognize the host-appended transcript of a conversation the user referenced
 * with `@`; the readable `@title` stays in the message text.
 * @param block - one user content block.
 * @returns whether the block is model context the bubble does not show.
 */
export function isReferencedConversationContext(block: unknown): boolean {
  const text = block as { type?: string; text?: unknown } | null
  return text?.type === 'text' && typeof text.text === 'string'
    && /^\n<wangh-referenced-conversation>[^\n]*\n[\s\S]*\n<\/wangh-referenced-conversation>\n$/.test(text.text)
}

function contentParts(content: readonly unknown[]): {
  text: string
  attachments: PresentedAttachment[]
  rest: unknown[]
} {
  const texts: string[] = []
  const attachments: PresentedAttachment[] = []
  const rest: unknown[] = []
  for (const [index, block] of content.entries()) {
    if (isWorkspaceFileContext(block, content[index - 1]) || isReferencedConversationContext(block)) continue
    const b = block as { type?: string; text?: string; attachment?: unknown }
    if (b.type === 'text' && typeof b.text === 'string') texts.push(b.text)
    else if (b.type === 'image' && b.attachment !== undefined) {
      attachments.push({ type: 'image', image: { attachment: (b as UserImage).attachment } })
    }
    else if (b.type === 'file' && b.attachment !== undefined) {
      const file = (b as UserFile).attachment
      const path = workspaceFilePath(content[index + 1], block)
      attachments.push({ type: 'file', file, name: path?.split('/').at(-1) || file.name })
    }
    else rest.push(block)
  }
  return { text: texts.join(''), attachments, rest }
}

function retrySeconds(milliseconds: number): number {
  return Math.max(1, Math.ceil(milliseconds / 1_000))
}

interface RetryCountdown {
  deadline: number
  seconds: number
}

function failureMessage(
  message: string,
  code: unknown,
  t: ChatViewSlotProps['t'],
): string {
  if (code === 'INTERRUPTED') return t('message.failure.interrupted')
  const kind = modelFailureKind(displayFailure({ code, message }).code)
  switch (kind) {
    case 'account-signed-out': return t('message.failure.accountSignedOut')
    case 'account-sign-in-required': return t('message.failure.accountSignInRequired')
    case 'account-quota': return t('message.failure.accountQuota')
    case 'quota': return t('message.failure.quota')
    case 'missing-credential': return t('message.failure.missingCredential')
    case 'invalid-credential': return t('message.failure.auth')
    case 'rate-limit': return t('message.failure.rateLimit')
    case 'context-limit': return t('message.failure.contextLimit')
    case 'unsupported-content': return t('message.failure.unsupported')
    case 'model-unavailable': return t('message.failure.modelUnavailable')
    case 'timeout': return t('message.failure.timeout')
    case 'server': return t('message.failure.server')
    case 'empty-response': return t('message.failure.emptyResponse')
    case 'compaction-unsupported': return t('message.failure.compactionUnsupported')
    default: return t('message.failure.generic')
  }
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
          <TextShimmer active={active}>
            {t('message.retry.status', { label, retry: node.retry, maximum, seconds })}
          </TextShimmer>
        </span>
      </summary>
      <div className={css.retryDetails}>
        <div>
          <span className={css.retryDetailLabel}>{t('message.retry.delay')}</span>
          {t('duration.milliseconds', { milliseconds: Math.round(node.delayMs) })}
        </div>
        <div>
          <span className={css.retryDetailLabel}>{t('message.retry.failure')}</span>
          {failureMessage(node.failure.message, node.failure.code, t)}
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
        <span className={css.turnErrorTitle}>{node.code === 'ACCOUNT_SIGNED_OUT' || node.code === 'INTERRUPTED' ? t('message.accountStopped') : t('message.turnError')}</span>
        <span className={css.turnErrorMessage}>{failureMessage(node.message, node.code, t)}</span>
      </div>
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

/** Right-aligned bubble shared by user and steering rows. */
function UserStyleBubble({
  content, renderMessageImages, actions, pending = false, echo = false, referenceLabels = [], skillNames = [],
  previewAttachments, references, t,
}: {
  content: readonly unknown[]
  renderMessageImages: ChatNodeOwnerProps['renderMessageImages']
  /** Optional IconActions (or similar) below the bubble; receives the joined text. */
  actions?: (text: string) => ReactNode
  /** Whether this is the Host-authoritative pre-admission steering projection. */
  pending?: boolean
  /** Whether this is a local submission echo (invisible marker; the echo renders exactly like its durable replacement). */
  echo?: boolean
  /** Exact session mention labels associated by the adjacent recall node. */
  referenceLabels?: readonly string[]
  /** Skill names the step's `skill-invocation` injections loaded for this message. */
  skillNames?: readonly string[]
  /** Local submission-echo attachments replacing the content-derived attachment sequence. */
  previewAttachments?: readonly PresentedAttachment[]
  references?: Pick<ChatNodeOwnerProps, 'openFile' | 'openSkill' | 'openAttachment'>
  t: ChatViewSlotProps['t']
}): ReactNode {
  const { text, attachments: contentAttachments, rest } = contentParts(content)
  const attachments = previewAttachments ?? contentAttachments
  const compactImages = attachments.length > 1
  const truncated = (total: number): string => t('json.truncated', { total })
  const showBubble = text !== '' || rest.length > 0
  return (
    <div
      className={css.userRow}
      data-pending-steering={pending || undefined}
      data-submission-echo={echo || undefined}
    >
      <div className={css.userStack}>
        {attachments.length > 0 && (
          <div className={css.attachmentRow} data-message-attachments>
            {attachments.map((attachment, index) => attachment.type === 'image'
              ? (
                <Fragment key={`image:${index}`}>
                  {renderMessageImages({
                    images: [attachment.image],
                    align: 'end',
                    compact: compactImages,
                  })}
                </Fragment>
              )
              : (
                <button type="button" key={`file:${index}`} className={css.fileCard} title={attachment.name}
                  disabled={references?.openAttachment === undefined}
                  onClick={() => { references?.openAttachment?.(attachment.file) }}>
                  <FileTypeIcon path={attachment.name} className={css.fileIcon} />
                  <span className={css.fileContent}>
                    <span className={css.fileName}>{attachment.name}</span>
                    <span className={css.fileMeta}>
                      {[fileExtension(attachment.name).toUpperCase().slice(0, 8), fileSizeText(attachment.file.bytes)]
                        .filter(Boolean).join(' ')}
                    </span>
                  </span>
                </button>
              ))}
          </div>
        )}
        {showBubble && <div className={css.bubble}>
          {projectUserText(text, referenceLabels, skillNames, 'skill', references)}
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

/**
 * Render one local transcript or steering submission echo with the same
 * visual language and surface marker as the Host occurrence that replaces
 * it: draft text plus object-URL previews, visible from the submit click
 * until the durable `user/message` or steering occurrence renders.
 * @param props - the session snapshot's pending submission and render seats.
 * @returns the echoed user bubble.
 */
export function PendingSubmissionBubble({ submission, renderMessageImages, t }: {
  submission: PendingSubmission
  renderMessageImages: ChatNodeOwnerProps['renderMessageImages']
  t: ChatViewSlotProps['t']
}): ReactNode {
  const content = useMemo(
    () => (submission.text === '' ? [] : [{ type: 'text', text: submission.text }]),
    [submission.text],
  )
  const previewAttachments = useMemo<readonly PresentedAttachment[]>(
    () => submission.attachments.map(attachment => attachment.type === 'image'
      ? {
        type: 'image',
        image: {
          preview: {
            url: attachment.value.previewUrl,
            ...(attachment.value.name === undefined ? {} : { name: attachment.value.name }),
            ...(attachment.value.width === undefined ? {} : { width: attachment.value.width }),
            ...(attachment.value.height === undefined ? {} : { height: attachment.value.height }),
          },
        },
      }
      : { type: 'file', file: attachment.value, name: attachment.value.name }),
    [submission.attachments],
  )
  return (
    <UserStyleBubble
      content={content}
      previewAttachments={previewAttachments}
      renderMessageImages={renderMessageImages}
      pending={submission.placement === 'steering'}
      echo
      t={t}
      actions={text => (
        <MessageIconActions
          text={text}
          time={submission.time}
          clock="start"
          className={css.actions}
          t={t}
        />
      )}
    />
  )
}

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


/** User and admitted-steering keyed Chat renderer. */
export const UserMessageNodeView = memo(function UserMessageNodeView({
  node, renderMessageImages, openFile, openSkill, openAttachment, editMessage, useSession, useChat, t,
}: ChatNodeViewProps<'user' | 'steering'>) {
  const data = node.data
  const latestTurn = useChat(snapshot => snapshot.timeline.turnOrder.at(-1))
  // The Host status relay can lag behind or miss the durable turn end; a closed
  // latest Turn is idle even while that relay still reports running (as in ChatView).
  const latestClosed = useChat(snapshot => {
    const turn = snapshot.timeline.turnOrder.at(-1)
    return turn !== undefined && snapshot.timeline.turns.get(turn)?.status === 'closed'
  })
  const running = useSession(snapshot => snapshot.running) && !latestClosed
  const [editing, setEditing] = useState<{ text: string; references: string } | null>(null)
  const [editPending, setEditPending] = useState(false)
  const [editError, setEditError] = useState<string | null>(null)
  const editable = data.kind === 'user' && Number.isInteger(data.seq) && data.seq >= 0
    && (node.location.kind === 'turn' || node.location.kind === 'step') && node.location.turn.turn === latestTurn
    && data.content.every(block => block.type === 'text' || block.type === 'image' || block.type === 'file') ? data : undefined
  if (editing !== null && editable !== undefined && editMessage !== undefined) {
    const attachments = data.content.filter(block => block.type === 'image' || block.type === 'file')
    const attachmentPreview = data.content.filter((block, index) => block.type === 'image' || block.type === 'file'
      || isWorkspaceFileContext(block, data.content[index - 1]))
    if (editPending) return (
      <div data-message-replacing>
        <UserStyleBubble
          content={[...attachmentPreview, { type: 'text', text: editing.references + editing.text }]}
          renderMessageImages={renderMessageImages} references={{ openFile, openSkill, openAttachment }} pending t={t}
        />
        <div className={css.editProgress} role="status" aria-live="polite">
          <StateDot state="ongoing" />{t('message.sending')}
        </div>
      </div>
    )
    return (
      <div className={css.userRow}>
        {(attachments.length > 0 || editing.references !== '') && <UserStyleBubble
          content={[...attachmentPreview, { type: 'text', text: editing.references }]}
          renderMessageImages={renderMessageImages} references={{ openFile, openSkill, openAttachment }} t={t}
        />}
        <form className={css.messageEditor} onSubmit={(event) => {
          event.preventDefault()
          if (editPending || running || (!editing.text.trim() && attachments.length === 0 && !editing.references)) return
          setEditPending(true)
          setEditError(null)
          // An accepted edit keeps the revised bubble until the replacement Session view takes over;
          // restoring the original text here would flash it before the swap.
          void editMessage({
            ...editable,
            content: [...attachments, { type: 'text', text: editing.references + editing.text }],
          }).catch((error: unknown) => {
            setEditError(error instanceof Error ? error.message : t('message.editFailed'))
            setEditPending(false)
          })
        }}>
          <textarea
            aria-label={t('message.edit')}
            autoFocus
            value={editing.text}
            rows={Math.min(12, Math.max(3, editing.text.split('\n').length))}
            disabled={editPending}
            onChange={(event) => { setEditing({ ...editing, text: event.target.value }) }}
            onKeyDown={(event) => {
              // Keep native text editing shortcuts inside this editor.
              event.stopPropagation()
              if (event.nativeEvent.isComposing || event.nativeEvent.keyCode === 229 || event.repeat) return
              if (event.key === 'Escape' && !editPending) { event.preventDefault(); setEditing(null) }
              if (event.key === 'Enter' && (event.ctrlKey || event.metaKey)) {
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
      references={{ openFile, openSkill, openAttachment }}
      {...data.referenceLabels === undefined ? {} : { referenceLabels: data.referenceLabels }}
      {...data.skillNames === undefined ? {} : { skillNames: data.skillNames }}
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
      producer={data.producer}
      form={data.form}
      t={t}
    />
  )
})

/** Automatic compaction keyed Chat renderer. */
export const CompactionNodeView = memo(function CompactionNodeView({ node, useSession, t }: ChatNodeViewProps<'compaction'>) {
  const serverClock = useSession(s => s.serverClock)
  return node.data.kind === 'compaction-progress'
    ? <RunningStatus kind="compaction" startTime={node.data.time} serverClock={serverClock} t={t} />
    : <CompactionItem node={node.data} t={t} />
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
