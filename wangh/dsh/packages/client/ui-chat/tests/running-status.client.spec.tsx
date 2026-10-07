// @vitest-environment jsdom

import { act, cleanup, render } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { makeTranslate } from '@deepseek-ai/dsh-client-test-runtime'
import { zh as commonZh } from '@deepseek-ai/dsh-client-locale/src/locales/zh.ts'
import { RunningStatus } from '../src/client/chat/RunningStatus.tsx'
import { zh } from '../src/client/locale.ts'
import type { SessionSnapshot } from '@deepseek-ai/dsh-api-session-controller/client'

const t = makeTranslate(zh, commonZh)

beforeEach(() => { vi.useFakeTimers(); vi.setSystemTime(5_000) })
afterEach(() => { cleanup(); vi.useRealTimers(); vi.restoreAllMocks(); vi.unstubAllGlobals() })

function statusHarness(startTime?: number, serverClock?: SessionSnapshot['serverClock']) {
  const view = render(<RunningStatus startTime={startTime} serverClock={serverClock} t={t} />)
  return {
    ...view,
    content: () => view.container.querySelector('[data-chat-running] > :last-child'),
    set: (nextStartTime?: number, nextClock?: SessionSnapshot['serverClock']) => {
      view.rerender(<RunningStatus startTime={nextStartTime} serverClock={nextClock} t={t} />)
    },
  }
}

describe('RunningStatus', () => {
  it('waits for an open Turn start before allocating its clock', () => {
    const view = statusHarness()
    expect(view.content()?.textContent).toBe('正在回复')
    expect(vi.getTimerCount()).toBe(0)
    view.set(1_000)
    expect(view.content()?.textContent).toBe('正在回复，用时 4秒 ···')
    expect(view.content()?.querySelectorAll('[data-shimmer="true"]')).toHaveLength(1)
    expect(vi.getTimerCount()).toBe(1)
    view.set()
    expect(view.content()?.textContent).toBe('正在回复')
    expect(vi.getTimerCount()).toBe(0)
  })

  it('keeps the indicator mounted while a continuous run moves to the next Turn', () => {
    const view = statusHarness(1_000)
    const content = view.content()
    const status = view.getByRole('status')
    const initialText = content?.textContent
    act(() => { vi.advanceTimersByTime(2_000) })
    expect(content?.textContent).toBe('正在回复，用时 6秒 ···')
    expect(content?.textContent).not.toBe(initialText)
    view.set(7_000)
    expect(view.content()).toBe(content)
    expect(content?.textContent).toBe('正在回复，用时 0秒 ···')
    expect(vi.getTimerCount()).toBe(1)
    const nextTurnText = content?.textContent
    act(() => { vi.advanceTimersByTime(2_000) })
    expect(content?.textContent).toBe('正在回复，用时 2秒 ···')
    expect(content?.textContent).not.toBe(nextTurnText)
    expect(view.getByRole('status')).toBe(status)
    expect(status.textContent).toBe('正在回复')
    view.unmount()
    expect(vi.getTimerCount()).toBe(0)
  })

  it('keeps the duration nonnegative when the start is ahead of the local clock', () => {
    const view = statusHarness(6_000)
    expect(view.content()?.textContent).toBe('正在回复，用时 0秒 ···')
    expect(view.content()?.textContent).not.toContain('-')
    act(() => { vi.advanceTimersByTime(3_000) })
    expect(view.content()?.textContent).toBe('正在回复，用时 2秒 ···')
    expect(view.content()?.textContent).not.toContain('-')
  })

  it('uses the Host clock on resumed Turns even when the browser wall clock is wrong', () => {
    const view = statusHarness(500_000, { serverTime: 505_000, monotonicTime: performance.now() })
    expect(view.content()?.textContent).toBe('正在回复，用时 5秒 ···')
    act(() => {
      vi.setSystemTime(-3_600_000)
      vi.advanceTimersByTime(2_000)
    })
    expect(view.content()?.textContent).toBe('正在回复，用时 7秒 ···')
    view.set(500_000, { serverTime: 509_000, monotonicTime: performance.now() })
    expect(view.content()?.textContent).toBe('正在回复，用时 9秒 ···')
    expect(vi.getTimerCount()).toBe(1)
  })

  it('does not let wall-clock corrections jump the legacy Host fallback', () => {
    const view = statusHarness(1_000)
    act(() => {
      vi.setSystemTime(3_600_000)
      vi.advanceTimersByTime(1_000)
    })
    expect(view.content()?.textContent).toBe('正在回复，用时 5秒 ···')
  })

  it('suspends background refresh and catches up immediately when the tab returns', () => {
    const hidden = vi.spyOn(document, 'hidden', 'get').mockReturnValue(false)
    const view = statusHarness(1_000)
    act(() => { vi.advanceTimersByTime(2_000) })
    expect(view.content()?.textContent).toBe('正在回复，用时 6秒 ···')
    act(() => {
      hidden.mockReturnValue(true)
      document.dispatchEvent(new Event('visibilitychange'))
      vi.advanceTimersByTime(60_000)
    })
    expect(vi.getTimerCount()).toBe(0)
    expect(view.content()?.textContent).toBe('正在回复，用时 6秒 ···')
    act(() => {
      hidden.mockReturnValue(false)
      document.dispatchEvent(new Event('visibilitychange'))
    })
    expect(view.content()?.textContent).toBe('正在回复，用时 1分6秒 ···')
    expect(vi.getTimerCount()).toBe(1)
    view.unmount()
    expect(vi.getTimerCount()).toBe(0)
    document.dispatchEvent(new Event('visibilitychange'))
    expect(vi.getTimerCount()).toBe(0)
  })

  it('reanchors to another Session clock without keeping the prior Turn duration', () => {
    const view = statusHarness(500_000, { serverTime: 505_000, monotonicTime: performance.now() })
    act(() => { vi.advanceTimersByTime(2_000) })
    view.set(10_000, { serverTime: 11_000, monotonicTime: performance.now() })
    expect(view.content()?.textContent).toBe('正在回复，用时 1秒 ···')
    expect(vi.getTimerCount()).toBe(1)
  })
})
