// Shared IconActions chrome for user and assistant messages: copy
// live, optional branch wiring, and an optional date-aware clock.

import { useCallback, useEffect, useId, useRef, useState, type ReactNode } from 'react'
import {
  IconBranchOutline16, IconCheckOutline16, IconCopyOutline16, IconEditOutline16, Tooltip, writeClipboard,
} from '@deepseek-ai/dsh-client-ui-primitives'
import type { ChatViewSlotProps } from '../contract/slots.ts'
import { formatLatencySeconds, formatMessageClock, formatRunDuration, formatTokensPerSecond } from './message-chrome.ts'
import { useCalendarDay } from './use-calendar-day.ts'
import css from './MessageIconActions.module.css'

export interface MessageIconActionsProps {
  /** Plain text the copy action writes. */
  text: string
  /** Unix epoch ms for the clock label; omitted for transient messages. */
  time?: number | undefined
  /** Turn wall time in ms; revealed with the settled-turn hover chrome. */
  runMs?: number | undefined
  /** Turn first-step TTFT in ms; revealed with the settled-turn hover chrome. */
  ttftMs?: number | undefined
  /** Turn decode throughput; revealed with the settled-turn hover chrome. */
  tokensPerSecond?: number | undefined
  /** Slot-rendered metrics appended to the built-in settled-turn readings. */
  extraMetrics?: ReactNode
  /** Clock before icons (user) or after (assistant). */
  clock: 'start' | 'end'
  /** Fork the session at this message; omission hides the branch action. */
  onBranch?: (() => void) | undefined
  /** Open the sent message editor. */
  onEdit?: (() => void) | undefined
  editPending?: boolean | undefined
  /** The message is not a completed transcript tail, so branch stays visible but unavailable. */
  branchUnavailable?: boolean | undefined
  /** Parent layout class composed onto the actions row. */
  className?: string | undefined
  /**
   * Slot-rendered actions owned by independent plugins, placed between the
   * built-in copy and branch controls.
   */
  extraActions?: ReactNode
  /** The owning view's locale seat, passed down as a plain prop. */
  t: ChatViewSlotProps['t']
}

/**
 * Copy, branch, timestamp, and settled-turn metrics shared by user and assistant chrome.
 * @param props - Message action and metric values.
 * @returns The actions row element.
 */
export function MessageIconActions({
  text, time, runMs, ttftMs, tokensPerSecond, extraMetrics, clock, onBranch,
  branchUnavailable = false, onEdit, editPending = false, className, extraActions, t,
}: MessageIconActionsProps) {
  const day = useCalendarDay()
  const reasonId = useId()
  // Same success chrome as CodeBlock: a short check swap after the write,
  // gated so re-clicks during the window neither re-copy nor stack timers.
  const [copied, setCopied] = useState(false)
  const copyPending = useRef(false)
  const copyTimer = useRef<ReturnType<typeof setTimeout> | null>(null)
  const copyEpoch = useRef(0)
  useEffect(() => () => {
    copyEpoch.current += 1
    copyPending.current = false
    if (copyTimer.current !== null) clearTimeout(copyTimer.current)
  }, [])
  const onCopy = useCallback(() => {
    if (copied || copyPending.current) return
    const epoch = copyEpoch.current
    copyPending.current = true
    void writeClipboard(text).then((ok) => {
      if (epoch !== copyEpoch.current) return
      copyPending.current = false
      if (!ok) return
      setCopied(true)
      copyTimer.current = window.setTimeout(() => {
        copyTimer.current = null
        setCopied(false)
      }, 1000)
    })
  }, [copied, text])
  const timeEl = time === undefined ? null : (
    <span className={clock === 'start' ? css.timeStart : css.timeEnd}>
      {formatMessageClock(time, t, day)}
    </span>
  )
  // Runtime and billing readings share the timestamp's hover-revealed chrome.
  const metrics = [
    {
      key: 'run',
      value: runMs === undefined ? undefined : t('message.ranFor', { duration: formatRunDuration(runMs, t) }),
    },
    {
      key: 'ttft',
      value: ttftMs === undefined ? undefined : t('message.ttft', { seconds: formatLatencySeconds(ttftMs) }),
    },
    {
      key: 'throughput',
      value: tokensPerSecond === undefined
        ? undefined
        : t('message.tokensPerSecond', { tps: formatTokensPerSecond(tokensPerSecond) }),
    },
    { key: 'extra', value: extraMetrics },
  ].filter((metric): metric is { key: string; value: Exclude<ReactNode, null | undefined | false> } => (
    metric.value !== undefined && metric.value !== null && metric.value !== false
  ))
  const metricsEl = metrics.length === 0 ? null : (
    <span className={css.metrics}>
      {metrics.map(metric => (
        <span key={metric.key} className={css.metric}>{metric.value}</span>
      ))}
    </span>
  )
  return (
    <div className={className === undefined ? css.actions : `${css.actions} ${className}`}>
      {clock === 'start' ? timeEl : null}
      <Tooltip label={copied ? t('copied') : t('copy')} side="bottom">
        <button type="button" data-copy-message="" className={css.action} aria-label={copied ? t('copied') : t('copy')} onClick={onCopy}>
          {copied ? <IconCheckOutline16 /> : <IconCopyOutline16 />}
        </button>
      </Tooltip>
      {extraActions}
      {onEdit !== undefined && (
        <Tooltip label={t('message.edit')} side="bottom">
          <button
            type="button"
            className={css.action}
            aria-label={t('message.edit')}
            aria-busy={editPending || undefined}
            disabled={editPending}
            onClick={onEdit}
          ><IconEditOutline16 /></button>
        </Tooltip>
      )}
      {onBranch !== undefined && (
        <Tooltip label={branchUnavailable ? t('message.branchUnavailable') : t('message.branch')} side="bottom">
          {/* Native disabled buttons do not deliver the hover/focus events Tooltip needs. */}
          <button
            type="button"
            className={css.action}
            aria-label={t('message.branch')}
            aria-disabled={branchUnavailable || undefined}
            aria-describedby={branchUnavailable ? reasonId : undefined}
            data-unavailable={branchUnavailable || undefined}
            onClick={branchUnavailable ? undefined : onBranch}
          >
            <IconBranchOutline16 />
          </button>
        </Tooltip>
      )}
      {onBranch !== undefined && branchUnavailable && (
        <span id={reasonId} className={css.visuallyHidden}>{t('message.branchUnavailable')}</span>
      )}
      {clock === 'end' ? timeEl : null}
      {metricsEl}
    </div>
  )
}
