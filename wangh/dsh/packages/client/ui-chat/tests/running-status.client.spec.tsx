// @vitest-environment jsdom

import { act, cleanup, render } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { bindSnapshotSelector, makeTranslate } from '@deepseek-ai/dsh-client-test-runtime'
import { IconCompactOutlineRegular } from '@deepseek-ai/dsh-client-ui-primitives/client'
import { createSnapshotStore } from '@deepseek-ai/dsh-client-store'
import { zh as commonZh } from '@deepseek-ai/dsh-client-locale/src/locales/zh.ts'
import { RunningStatus } from '../src/client/chat/RunningStatus.tsx'
import { CompactionNodeView } from '../src/client/chat/MessageItem.tsx'
import type { ChatNodeViewProps } from '../src/client/contract/slots.ts'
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
    set: (nextStartTime?: number, nextClock?: SessionSnapshot['serverClock'], paused = false) => {
      view.rerender(<RunningStatus startTime={nextStartTime} serverClock={nextClock} paused={paused} t={t} />)
    },
  }
}

describe('RunningStatus', () => {
  it('uses the automatic compaction event and Session clock, then releases its timer at the checkpoint', () => {
    const props = {
      t,
      useSession: bindSnapshotSelector(createSnapshotStore({
        serverClock: { serverTime: 505_000, monotonicTime: performance.now() },
      })),
      node: {
        key: 'compaction-running', kind: 'compaction', id: 'running', target: 'chat',
        anchorSeq: 10, location: { kind: 'session' }, visibility: 'visible',
        data: { kind: 'compaction-progress', status: 'running', time: 500_000 },
      },
    } as ChatNodeViewProps<'compaction'>
    const preview = { openCompaction: vi.fn(), useCompactionPreview: bindSnapshotSelector(createSnapshotStore(false)) }
    const view = render(<CompactionNodeView {...props} {...preview} />)
    expect(view.getByText('正在压缩，用时 5秒')).toBeTruthy()
    act(() => { vi.advanceTimersByTime(2_000) })
    expect(view.getByText('正在压缩，用时 7秒')).toBeTruthy()
    view.rerender(<CompactionNodeView {...props} {...preview} node={{
      ...props.node,
      data: {
        kind: 'compaction', seq: 12, time: 507_000, summaryEventSeq: null,
        shadowedItemCount: 16, shadowedTokenCount: 11_309,
      },
    }} />)
    expect(view.queryByRole('status')).toBeNull()
    expect(view.getByText('已压缩 16 条历史记录（约 11309 toks）')).toBeTruthy()
    expect(vi.getTimerCount()).toBe(0)
  })

  it('keeps compaction elapsed time across background suspension with the reply shimmer and no tick announcements', () => {
    const hidden = vi.spyOn(document, 'hidden', 'get').mockReturnValue(false)
    const view = render(<RunningStatus kind="compaction" startTime={500_000}
      serverClock={{ serverTime: 505_000, monotonicTime: performance.now() }} t={t} />)
    expect(view.getByText('正在压缩，用时 5秒')).toBeTruthy()
    const status = view.getByRole('status')
    expect(status.textContent).toBe('正在压缩')
    expect(view.container.querySelector('[data-running-kind="compaction"] [data-shimmer]')).not.toBeNull()
    expect(view.container.textContent).not.toMatch(/[.·…]/)
    const expectedIcon = render(<IconCompactOutlineRegular />)
    expect(view.container.querySelector('[data-compaction-icon="context"] path')?.getAttribute('d'))
      .toBe(expectedIcon.container.querySelector('path')?.getAttribute('d'))
    act(() => {
      hidden.mockReturnValue(true)
      document.dispatchEvent(new Event('visibilitychange'))
      vi.setSystemTime(-3_600_000)
      vi.advanceTimersByTime(60_000)
    })
    expect(vi.getTimerCount()).toBe(0)
    expect(view.getByText('正在压缩，用时 5秒')).toBeTruthy()
    act(() => {
      hidden.mockReturnValue(false)
      document.dispatchEvent(new Event('visibilitychange'))
    })
    expect(view.getByText('正在压缩，用时 1分5秒')).toBeTruthy()
    expect(view.getByRole('status')).toBe(status)
    expect(status.textContent).toBe('正在压缩')
    expect(vi.getTimerCount()).toBe(1)
    view.unmount()
    expect(vi.getTimerCount()).toBe(0)
  })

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

it('freezes the duration while paused and resumes from the Turn start', () => {
    const view = statusHarness(1_000)
    expect(view.content()?.textContent).toBe('正在回复，用时 4秒 ···')
    view.set(1_000, undefined, true)
    expect(vi.getTimerCount()).toBe(0)
    act(() => { vi.advanceTimersByTime(5_000) })
    expect(view.content()?.textContent).toBe('正在回复，用时 4秒 ···')
    view.set(1_000)
    expect(view.content()?.textContent).toBe('正在回复，用时 9秒 ···')
    expect(vi.getTimerCount()).toBe(1)
  })
