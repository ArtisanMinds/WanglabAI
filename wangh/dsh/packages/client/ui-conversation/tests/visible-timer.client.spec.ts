// @vitest-environment jsdom
import { afterEach, expect, it, vi } from 'vitest'
import { startVisibleTimer } from '../src/client/visible-timer.ts'

afterEach(() => { vi.useRealTimers(); vi.restoreAllMocks() })

it('pauses hidden display clocks and catches up immediately when visible', () => {
  vi.useFakeTimers()
  let hidden = false
  vi.spyOn(document, 'hidden', 'get').mockImplementation(() => hidden)
  const tick = vi.fn()
  const dispose = startVisibleTimer(tick, 1000)
  expect(tick).toHaveBeenCalledTimes(1)
  hidden = true
  document.dispatchEvent(new Event('visibilitychange'))
  vi.advanceTimersByTime(60_000)
  expect(tick).toHaveBeenCalledTimes(1)
  hidden = false
  document.dispatchEvent(new Event('visibilitychange'))
  expect(tick).toHaveBeenCalledTimes(2)
  vi.advanceTimersByTime(1000)
  expect(tick).toHaveBeenCalledTimes(3)
  dispose()
  document.dispatchEvent(new Event('visibilitychange'))
  vi.advanceTimersByTime(2000)
  expect(tick).toHaveBeenCalledTimes(3)
})

it('stops completed countdowns even after returning to the page', () => {
  vi.useFakeTimers()
  vi.spyOn(document, 'hidden', 'get').mockReturnValue(false)
  const tick = vi.fn(() => false)
  const dispose = startVisibleTimer(tick, 250)
  document.dispatchEvent(new Event('visibilitychange'))
  vi.advanceTimersByTime(1000)
  expect(tick).toHaveBeenCalledTimes(1)
  dispose()
})
