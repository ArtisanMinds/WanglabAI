/** Running Turn clock isolated from the transcript's render cycle. */
import { memo, useEffect, useMemo, useState } from 'react'
import { IconEditOutlineRegular, TextShimmer } from '@deepseek-ai/dsh-client-ui-primitives'
import type { SessionSnapshot } from '@deepseek-ai/dsh-api-session-controller/client'
import type { ChatViewSlotProps } from '../contract/slots.ts'
import { startVisibleTimer } from '../visible-timer.ts'
import { formatRunDuration, LIVE_RUN_CLOCK_INTERVAL_MS } from './message-chrome.ts'
import a11yCss from './accessibility.module.css'
import css from './ChatView.module.css'

interface RunningStatusProps {
  readonly startTime: number | undefined
  readonly serverClock?: SessionSnapshot['serverClock']
  readonly t: ChatViewSlotProps['t']
}

/**
 * Show live elapsed time after the current Turn's content without announcing ticks.
 * @param props - Current Turn start time and localized copy.
 * @returns the blue running indicator; mount only while the Session is running.
 */
export const RunningStatus = memo(function RunningStatus({ startTime, serverClock, t }: RunningStatusProps) {
  const [now, setNow] = useState(() => performance.now())
  // The opening Host sample and Turn start share one clock. Advance it with
  // the browser's monotonic clock so local clock corrections cannot jump the duration.
  // Older Hosts retain the wall-clock fallback, sampled once per Turn rather than every tick.
  const clock = useMemo(() => {
    const monotonicTime = performance.now()
    return {
      monotonicTime,
      time: serverClock === undefined ? Date.now()
        : serverClock.serverTime + Math.max(0, monotonicTime - serverClock.monotonicTime),
    }
  }, [startTime, serverClock])
  useEffect(() => {
    if (startTime === undefined) return
    return startVisibleTimer(() => { setNow(performance.now()) }, LIVE_RUN_CLOCK_INTERVAL_MS)
  }, [startTime, serverClock])
  const label = startTime === undefined ? t('chat.deepDiving') : t('chat.deepDivingFor', {
    duration: formatRunDuration(Math.max(0, clock.time + Math.max(0, now - clock.monotonicTime) - startTime), t)
      .map(part => part.text).join(''),
  })
  return (
    <div className={css.running} data-chat-running>
      <span className={a11yCss.visuallyHidden} role="status" aria-live="polite" aria-atomic="true">{t('chat.deepDiving')}</span>
      <span className={css.runningDivider} aria-hidden="true" />
      <span className={css.runningContent}>
        <span className={css.runningIcon} aria-hidden="true"><IconEditOutlineRegular /></span>
        <TextShimmer active className={css.runningText}>{label}</TextShimmer>
      </span>
    </div>
  )
})
