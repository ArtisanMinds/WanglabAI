/** Running reply and compaction clock isolated from the transcript's render cycle. */
import { memo, useEffect, useMemo, useState } from 'react'
import { IconCompactOutlineRegular, IconEditOutlineRegular, TextShimmer } from '@deepseek-ai/dsh-client-ui-primitives'
import type { SessionSnapshot } from '@deepseek-ai/dsh-api-session-controller/client'
import type { ChatViewSlotProps } from '../contract/slots.ts'
import { startVisibleTimer } from '../visible-timer.ts'
import { formatRunDuration, LIVE_RUN_CLOCK_INTERVAL_MS } from './message-chrome.ts'
import a11yCss from './accessibility.module.css'
import css from './ChatView.module.css'

interface RunningStatusProps {
  readonly startTime: number | undefined
  readonly serverClock?: SessionSnapshot['serverClock']
  /** Freeze the shown duration while the Client cannot observe the Session. */
  readonly paused?: boolean
  /** Keep the slot without showing or announcing the status: the Session stopped before its Turn closed. */
  readonly holding?: boolean
  readonly t: ChatViewSlotProps['t']
  readonly kind?: 'reply' | 'compaction'
}

/**
 * Show live elapsed time without announcing ticks.
 * @param props - Operation start time, Host clock, presentation kind, and localized copy.
 * @returns the running indicator; mount only while the operation is running.
 */
export const RunningStatus = memo(function RunningStatus({ startTime, serverClock, paused = false, holding = false, t, kind = 'reply' }: RunningStatusProps) {
  const [now, setNow] = useState(() => performance.now())
  // The opening Host sample and operation start share one clock. Advance it with
  // the browser's monotonic clock so local clock corrections cannot jump the duration.
  // Older Hosts retain the wall-clock fallback, sampled once per operation rather than every tick.
  const clock = useMemo(() => {
    const monotonicTime = performance.now()
    return {
      monotonicTime,
      time: serverClock === undefined ? Date.now()
        : serverClock.serverTime + Math.max(0, monotonicTime - serverClock.monotonicTime),
    }
  }, [startTime, serverClock])
  useEffect(() => {
    if (startTime === undefined || paused || holding) return
    return startVisibleTimer(() => { setNow(performance.now()) }, LIVE_RUN_CLOCK_INTERVAL_MS)
  }, [startTime, serverClock, paused, holding])
  const compaction = kind === 'compaction'
  const status = t(compaction ? 'message.compaction.running' : 'chat.deepDiving')
  const label = startTime === undefined ? status : t(compaction ? 'message.compaction.runningFor' : 'chat.deepDivingFor', {
    duration: formatRunDuration(Math.max(0, clock.time + Math.max(0, now - clock.monotonicTime) - startTime), t)
      .map(part => part.text).join(''),
  })
  return (
    <div className={css.running} data-holding={holding ? '' : undefined} aria-hidden={holding || undefined} data-running-kind={kind} data-chat-running={compaction ? undefined : true} data-state={compaction ? 'running' : undefined}>
      <span className={a11yCss.visuallyHidden} role="status" aria-live="polite" aria-atomic="true">{status}</span>
      {!compaction && <span className={css.runningDivider} aria-hidden="true" />}
      <span className={css.runningContent}>
        <span className={css.runningIcon} aria-hidden="true" data-compaction-icon={compaction ? 'context' : undefined}>
          {compaction ? <IconCompactOutlineRegular /> : <IconEditOutlineRegular />}
        </span>
        {compaction ? <span className={css.runningText}>{label}</span>
          : <TextShimmer active className={css.runningText}>{label}</TextShimmer>}
      </span>
    </div>
  )
})
