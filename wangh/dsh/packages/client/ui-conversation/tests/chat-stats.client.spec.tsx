// @vitest-environment jsdom
// StatsLine (composer.dock entry): totals derivation + the RFC hard
// acceptance — zero renders during streaming.

import { afterEach, describe, expect, it, vi } from 'vitest'
import { act, cleanup, fireEvent, render, waitFor } from '@testing-library/react'
import type {
  AssistantMessageNode, ConversationSnapshot, SessionId, ToolResultNode,
} from '@deepseek-ai/dsh-client-runtime/client'
import { EMPTY_CONVERSATION_VIEWS } from '@deepseek-ai/dsh-client-runtime/client'
import { bindSnapshotSelector } from '@deepseek-ai/dsh-client-test-runtime'
import { makeTranslate } from '@deepseek-ai/dsh-client-test-runtime'
import { en as commonEn } from '@deepseek-ai/dsh-client-locale/src/locales/en.ts'
import {
  StatsLine, billingRetryDelay, contextOccupancy, deriveStats,
  formatCost, formatDuration, formatTokens, type StatsLineProps,
} from '../src/client/chat/StatsLine.tsx'
import { en, zh } from '../src/client/locales.ts'
import { createBillingStore } from '../src/client/stores.ts'
import { TurnTimePanel, TurnUsagePanel } from '../src/client/chat/TurnUsagePanel.tsx'
import { TurnUsageMetric } from '../src/client/chat/TurnUsageMetric.tsx'
import type { BillingSummary } from '../src/client/contract/billing.ts'
import { chatSnapshotFixture } from './chat-snapshot-fixture.client.ts'

const tEn: StatsLineProps['t'] = makeTranslate(en, commonEn)

afterEach(() => {
  cleanup()
  vi.unstubAllGlobals()
  vi.restoreAllMocks()
  vi.useRealTimers()
})

it('shows the recorded reasoning effort and image choices without image cache statistics', () => {
  const usage = { uncachedInputTokens: 20, outputTokens: 10, totalTokens: 30, cacheReadTokens: 0,
    routes: [{ provider: 'route', model: 'GPT', reasoningEffort: 'high' }] }
  const view = render(<TurnUsagePanel usage={usage} t={tEn} />)
  fireEvent.click(view.getByRole('button'))
  expect(view.getByText('Effort').nextElementSibling?.textContent).toBe('High')
  view.rerender(<TurnUsagePanel usage={{ ...usage, routes: [{ provider: 'image', model: 'Image 2.5' }] }}
    options={{ model: 'Image 2.5', imageGeneration: { resolution: '2K', aspectRatio: 'auto' } }} t={tEn} />)
  expect(view.getByText('Quality').nextElementSibling?.textContent).toBe('2K')
  expect(view.getByText('Aspect ratio').nextElementSibling?.textContent).toBe('Auto')
  expect(view.queryByText('Cache hit')).toBeNull()
  expect(view.queryByText('Cached input')).toBeNull()
  expect(view.queryByText('Cache write')).toBeNull()
  expect(view.queryByText('Effort')).toBeNull()
})

const SID = 's1' as SessionId
const billingStores = new WeakMap<object, ReturnType<ReturnType<typeof createBillingStore>['create']>>()

it.each([
  { locale: en, label: 'Time to first token', short: '0.742s', longer: '23.622s', minutes: '2m 11s' },
  { locale: zh, label: '首字用时', short: '0.742秒', longer: '23.622秒', minutes: '2分11秒' },
])('preserves first-token milliseconds in the $label popover', ({ locale, label, short, longer, minutes }) => {
  const t = makeTranslate(locale, commonEn)
  const view = render(<TurnTimePanel runMs={59_194} ttftMs={742} t={t} />)
  fireEvent.click(view.getByRole('button'))
  expect(view.getByText(label).nextElementSibling?.textContent).toBe(short)
  view.rerender(<TurnTimePanel runMs={59_194} ttftMs={23_622} t={t} />)
  expect(view.getByText(label).nextElementSibling?.textContent).toBe(longer)
  view.rerender(<TurnTimePanel runMs={150_000} ttftMs={131_450} t={t} />)
  expect(view.getByText(label).nextElementSibling?.textContent).toBe(minutes)
  view.rerender(<TurnTimePanel runMs={59_194} t={t} />)
  expect(view.queryByText(label)).toBeNull()
})

it('shows cache writes from a settled Anthropic receipt in the open turn popover', () => {
  const billing = createBillingStore().create()
  const native = { uncachedInputTokens: 2, outputTokens: 72, totalTokens: 207107 }
  const view = render(<TurnUsageMetric turn={1} usage={native}
    useStore={bindSnapshotSelector(billing)} actions={billing.actions} t={tEn} />)
  fireEvent.click(view.getByRole('button'))
  expect(view.queryByText('Cache write')).toBeNull()
  act(() => billing.actions.apply({
    state: 'settled', turn: 1, turnCost: '0.01', turnCosts: { '1': '0.01' },
    conversationCost: '0.01', currency: 'CNY',
    turnUsages: { '1': {
      uncachedInputTokens: 2, cacheReadTokens: 201873, cacheWriteTokens: 5160,
      outputTokens: 72, totalTokens: 207107,
    } },
  }))
  expect(view.getByText('Uncached input').nextElementSibling?.textContent).toBe('2')
  expect(view.getByText('Cached input').nextElementSibling?.textContent).toBe('201,873')
  expect(view.getByText('Cache write').nextElementSibling?.textContent).toBe('5,160')
  expect(view.getByText('Output').nextElementSibling?.textContent).toBe('72')
  expect(view.getByRole('dialog').textContent).toContain('207,107')
})

it('updates an open turn popover with search usage without counting native tokens twice', () => {
  const billing = createBillingStore().create()
  const native = { uncachedInputTokens: 14501, outputTokens: 3256, totalTokens: 17757, cacheReadTokens: 0 }
  const view = render(<TurnUsageMetric turn={1} usage={native}
    useStore={bindSnapshotSelector(billing)} actions={billing.actions} t={tEn} />)
  fireEvent.click(view.getByRole('button'))
  expect(view.getByText('Cache hit').nextElementSibling?.textContent).toBe('0%')
  const receipt = {
    state: 'settled', turn: 1, turnCost: '0.06', turnCosts: { '1': '0.06' },
    conversationCost: '0.07', currency: 'CNY',
    turnUsages: { '1': {
      uncachedInputTokens: 82030, cacheReadTokens: 15488, cacheWriteTokens: 0,
      outputTokens: 8214, totalTokens: 105732,
    } },
  } satisfies BillingSummary
  act(() => billing.actions.apply(receipt))
  expect(view.getByText('Cache hit').nextElementSibling?.textContent).toBe('15.9%')
  expect(view.getByText('Cached input').nextElementSibling?.textContent).toBe('15,488')
  expect(view.getByText('Uncached input').nextElementSibling?.textContent).toBe('82,030')
  expect(view.getByText('Output').nextElementSibling?.textContent).toBe('8,214')
  expect(view.getByRole('dialog').textContent).toContain('105,732')
  expect(view.getByRole('dialog').textContent).toContain('0.06')

  const first = billing.getSnapshot().turnUsages['1']
  act(() => billing.actions.apply(structuredClone(receipt)))
  expect(billing.getSnapshot().turnUsages['1']).toBe(first)

  // Authoritative receipts can correct provider estimates downward as well.
  act(() => billing.actions.apply({ ...receipt, turnUsages: { '1': {
    uncachedInputTokens: 100, cacheReadTokens: 0, cacheWriteTokens: 0,
    outputTokens: 10, totalTokens: 110,
  } } }))
  expect(view.getByText('Cache hit').nextElementSibling?.textContent).toBe('0%')
  expect(view.getByText('Uncached input').nextElementSibling?.textContent).toBe('100')

  act(() => billing.actions.apply({ ...receipt, state: 'pending', active: false, turnUsages: {} }))
  expect(view.getByText('Uncached input').nextElementSibling?.textContent).toBe('14,501')
  expect(billing.getSnapshot().turnUsages).toEqual({})
})

it('displays turn cache counts and the share of prompt tokens, including known zero hits', () => {
  const view = render(<TurnUsagePanel t={tEn} usage={{
    uncachedInputTokens: 1873, outputTokens: 669, totalTokens: 135790,
    cacheReadTokens: 133248, cacheWriteTokens: 0,
  }} />)
  fireEvent.click(view.getByRole('button'))
  expect(view.getByText('Cache hit').nextElementSibling?.textContent).toBe('98.6%')
  expect(view.getByText('Cached input').nextElementSibling?.textContent).toBe('133,248')
  expect(view.getByText('Uncached input').nextElementSibling?.textContent).toBe('1,873')

  view.rerender(<TurnUsagePanel t={tEn} usage={{
    uncachedInputTokens: 135887, outputTokens: 3865, totalTokens: 139752,
    cacheReadTokens: 0, cacheWriteTokens: 0,
  }} />)
  expect(view.getByText('Cache hit').nextElementSibling?.textContent).toBe('0%')
  expect(view.getByText('Cached input').nextElementSibling?.textContent).toBe('0')

  view.rerender(<TurnUsagePanel t={tEn} usage={{
    uncachedInputTokens: 100, outputTokens: 10, totalTokens: 200,
  }} />)
  expect(view.queryByText('Cache hit')).toBeNull()
  expect(view.queryByText('Cached input')).toBeNull()
})

const assistant = (seq: number, turn: number, usage?: unknown): AssistantMessageNode => ({
  kind: 'assistant', seq, time: seq * 1_000, turn, step: seq, blocks: [{ kind: 'text', text: `t${seq}` }],
  ...(usage === undefined ? {} : { usage }),
})

function snapshotBase(): ConversationSnapshot {
  return {
    sessionId: SID, views: EMPTY_CONVERSATION_VIEWS, chat: chatSnapshotFixture(),
    nodes: [], turnTimings: new Map(), turnEnds: new Map(), partial: null, runningCalls: [],
    pending: [], queue: [], running: false, composerPhase: 'active', removed: false, openState: 'open', openError: null,
    hasMore: false, loadingOlder: false, promptError: null, blank: false, subagent: null, lastAgentError: null,
  }
}

function makeSource(init?: Partial<ConversationSnapshot>) {
  const initial = { ...snapshotBase(), ...init }
  let snap: ConversationSnapshot = {
    ...initial,
    chat: init?.chat ?? chatSnapshotFixture({
      nodes: initial.nodes,
      partial: initial.partial,
      runningCalls: initial.runningCalls,
      turnTimings: initial.turnTimings,
      turnEnds: initial.turnEnds,
    }),
  }
  const subs = new Set<() => void>()
  return {
    set: (next: Partial<ConversationSnapshot>) => {
      const merged = { ...snap, ...next }
      snap = {
        ...merged,
        chat: next.chat ?? (next.nodes === undefined && next.turnTimings === undefined ? snap.chat : chatSnapshotFixture({
          nodes: merged.nodes,
          partial: merged.partial,
          runningCalls: merged.runningCalls,
          turnTimings: merged.turnTimings,
          turnEnds: merged.turnEnds,
        })),
      }
      for (const fn of [...subs]) fn()
    },
    source: {
      getSnapshot: () => snap,
      subscribe: (fn: () => void) => {
        subs.add(fn)
        return () => subs.delete(fn)
      },
    },
  }
}

describe('deriveStats', () => {
  it('counts turns and steps and never folds node usage into accounting', () => {
    const stats = deriveStats([
      assistant(1, 1, { inputTokens: 100, outputTokens: 50, cacheReadTokens: 900 }),
      assistant(2, 1, { inputTokens: 100, outputTokens: 50 }),
      assistant(3, 2),
    ])
    expect(stats.turns).toBe(2)
    expect(stats.steps).toBe(3)
    // The window fold's counts are only the fallback for assemblies without
    // the sessionStats projection; the paged window is not an accounting
    // source either, so the fold exposes no billing fields (billing rides the
    // tokenUsage projection); decodeTokens is a throughput input, not a
    // billed total.
    expect(Object.keys(stats).sort()).toEqual(
      ['decodeMs', 'decodeTokens', 'llmMs', 'steps', 'toolMs', 'ttftMs', 'ttftSteps', 'turns'],
    )
  })

  it('ignores tool results with no call time', () => {
    const tool: ToolResultNode = {
      kind: 'tool-result', seq: 5, time: 5_000, callId: 'c', call: null, callTime: null, content: [],
      isError: false, callView: null, resultView: null, subCalls: [],
    }
    const stats = deriveStats([tool, assistant(1, 1)])
    expect(stats.steps).toBe(1)
    expect(stats.toolMs).toBe(0)
  })

  it('sums LLM wall time from assistant timing and tool wall time from call/result pairs', () => {
    const timed: AssistantMessageNode = {
      ...assistant(1, 1),
      timing: { stepStartTime: 1_000, firstTokenTime: 1_200, completedTime: 3_500 },
    }
    const untimed: AssistantMessageNode = {
      ...assistant(2, 1),
      timing: { stepStartTime: null, firstTokenTime: null, completedTime: 9_000 },
    }
    const tool: ToolResultNode = {
      kind: 'tool-result', seq: 5, time: 7_000, callId: 'c', call: null, callTime: 4_000, content: [],
      isError: false, callView: null, resultView: null, subCalls: [],
    }
    const stats = deriveStats([timed, untimed, tool])
    expect(stats.llmMs).toBe(2_500)
    expect(stats.toolMs).toBe(3_000)
  })

  it('sums ttft per recorded step and decode throughput inputs per usage-carrying step', () => {
    const sampled: AssistantMessageNode = {
      ...assistant(1, 1, { outputTokens: 40 }),
      timing: { stepStartTime: 1_000, firstTokenTime: 1_800, completedTime: 4_800 },
    }
    const ttftOnly: AssistantMessageNode = {
      ...assistant(2, 1),
      timing: { stepStartTime: 5_000, firstTokenTime: 5_400, completedTime: 7_400 },
    }
    const stats = deriveStats([sampled, ttftOnly, assistant(3, 2)])
    expect(stats.ttftMs).toBe(1_200)
    expect(stats.ttftSteps).toBe(2)
    // The usage-less step contributes no decode share, keeping the ratio honest.
    expect(stats.decodeMs).toBe(3_000)
    expect(stats.decodeTokens).toBe(40)
  })
})

describe('formatters', () => {
  it('formats token counts compactly', () => {
    expect(formatTokens(517)).toBe('517')
    expect(formatTokens(12_240)).toBe('12.2K')
    expect(formatTokens(517_000)).toBe('517K')
    expect(formatTokens(1_230_000)).toBe('1.2M')
  })

  it('formats durations under and over a minute', () => {
    expect(formatDuration(45_230)).toBe('45.2s')
    expect(formatDuration(162_000)).toBe('2m42s')
  })

  it('formats settled costs without rounding a small charge to zero', () => {
    expect(formatCost('0')).toBe('0.00')
    expect(formatCost('0.0002')).toBe('0.0002')
    expect(formatCost('0.043730')).toBe('0.04373')
    expect(formatCost('0.043818')).toBe('0.043818')
    expect(formatCost('0.00000000000000000019')).toBe('1.90e-19')
    expect(formatCost('-1')).toBeNull()
  })

  it('backs off billing retries and caps the delay', () => {
    expect(billingRetryDelay(0)).toBe(1_000)
    expect(billingRetryDelay(1)).toBe(2_000)
    expect(billingRetryDelay(4)).toBe(5_000)
    expect(billingRetryDelay(5)).toBe(5_000)
    expect(billingRetryDelay(-3)).toBe(1_000)
  })
})

describe('StatsLine billing lifecycle', () => {
  const USAGE = { uncachedInputTokens: 10, outputTokens: 5, cacheReadTokens: 90, cacheWriteTokens: 0 }
  function props(source: ReturnType<typeof makeSource>['source'], usage = USAGE): StatsLineProps {
    let billing = billingStores.get(source)
    if (billing === undefined) {
      billing = createBillingStore().create()
      billingStores.set(source, billing)
    }
    return {
      useSession: bindSnapshotSelector(source),
      useProjection: ((key: string) => key === 'tokenUsage' ? usage : undefined) as StatsLineProps['useProjection'],
      useStore: bindSnapshotSelector(billing), actions: billing.actions, t: tEn,
    }
  }
  const receipt = (cost: string, state: 'settled' | 'pending' = 'settled') => ({
    state, active: false, turn: 1, turnCost: cost, turnCosts: { '1': cost },
    conversationCost: cost, currency: 'CNY' as const,
  })

  it('shows compact conversation totals with the confirmed server receipt', async () => {
    const { source } = makeSource({ nodes: [assistant(1, 1)] })
    const loadBilling = vi.fn().mockResolvedValue(receipt('0.0002'))
    const view = render(<StatsLine {...props(source)} loadBilling={loadBilling} />)
    await waitFor(() => expect(billingStores.get(source)?.getSnapshot().turnCosts).toEqual({ '1': '0.0002' }))
    expect(loadBilling).toHaveBeenCalledOnce()
    expect(view.container.textContent).toContain('0.0002')
    expect(view.container.textContent).not.toContain('$')
  })

  it('uses weighted billed cache totals without substituting inherited transcript usage', async () => {
    const { source } = makeSource({ nodes: [assistant(1, 1)] })
    const summary = { ...receipt('0.02'), conversationUsage: {
      uncachedInputTokens: 50, cacheReadTokens: 240, cacheWriteTokens: 10,
      outputTokens: 20, totalTokens: 320,
    } }
    const loadBilling = vi.fn().mockResolvedValue(summary)
    const view = render(<StatsLine {...props(source)} loadBilling={loadBilling} />)
    await waitFor(() => expect(view.getByText('Input 300 Output 20')).toBeTruthy())
    fireEvent.focus(view.getByText('Cache hit 80%'))
    expect(view.getByRole('tooltip').textContent).toBe('Total cache read 240 · write 10')
    expect(view.getByText('Cost 0.02').querySelector('svg')).not.toBeNull()

    act(() => billingStores.get(source)!.actions.apply({ state: 'empty' }))
    expect(view.queryByText(/Input/)).toBeNull()
    expect(view.queryByText(/Cache hit/)).toBeNull()
    expect(view.queryByText(/Cost/)).toBeNull()
  })

  it('keeps confirmed charges after a stopped attempt without a completed assistant node', async () => {
    const { source } = makeSource({ nodes: [], running: false })
    const loadBilling = vi.fn().mockResolvedValue({ ...receipt('0.1'), conversationUsage: {
      ...USAGE, totalTokens: 105,
    } })
    const view = render(<StatsLine {...props(source)} loadBilling={loadBilling} />)
    await waitFor(() => expect(view.getByText('Cost 0.10')).toBeTruthy())
    expect(view.getByText('Input 100 Output 5')).toBeTruthy()
  })

  it('does not show cache metrics for an image-only conversation or query an idle blank draft', async () => {
    const { source } = makeSource({ nodes: [assistant(1, 1)] })
    const loadBilling = vi.fn().mockResolvedValue({ ...receipt('0.1'), conversationUsage: { ...USAGE, totalTokens: 105 },
      turnOptions: { '1': { model: 'image', imageGeneration: { resolution: '2K', aspectRatio: 'auto' } } },
    })
    const view = render(<StatsLine {...props(source)} loadBilling={loadBilling} />)
    await waitFor(() => expect(view.getByText('Cost 0.10')).toBeTruthy())
    expect(view.queryByText(/Cache hit/)).toBeNull()
    view.unmount()
    const draft = makeSource({ blank: true })
    loadBilling.mockClear()
    render(<StatsLine {...props(draft.source)} loadBilling={loadBilling} />)
    expect(loadBilling).not.toHaveBeenCalled()
  })

  it('loads billing before the first active step closes and refreshes on durable usage', async () => {
    const { source } = makeSource({ running: true })
    const loadBilling = vi.fn().mockResolvedValueOnce(receipt('0.2', 'pending')).mockResolvedValue(receipt('0.3'))
    const view = render(<StatsLine {...props(source)} loadBilling={loadBilling} />)
    await waitFor(() => expect(billingStores.get(source)?.getSnapshot().turnCosts).toEqual({ '1': '0.2' }))
    view.rerender(<StatsLine {...props(source, { ...USAGE, outputTokens: 6 })} loadBilling={loadBilling} />)
    await waitFor(() => expect(billingStores.get(source)?.getSnapshot().turnCosts).toEqual({ '1': '0.3' }))
    expect(loadBilling).toHaveBeenCalledTimes(2)
  })

  it('refreshes billing when a turn starts before its first step closes', async () => {
    const { source, set } = makeSource({ nodes: [assistant(1, 1)] })
    const loadBilling = vi.fn().mockResolvedValue(receipt('0.25'))
    render(<StatsLine {...props(source)} loadBilling={loadBilling} />)
    await waitFor(() => expect(loadBilling).toHaveBeenCalledOnce())
    act(() => set({ running: true }))
    await waitFor(() => expect(loadBilling).toHaveBeenCalledTimes(2))
  })

  it('polls pending receipts until settlement and cancels after unmount', async () => {
    vi.useFakeTimers()
    const { source } = makeSource({ running: true })
    const loadBilling = vi.fn().mockResolvedValueOnce(receipt('0', 'pending'))
      .mockResolvedValueOnce(receipt('0.1', 'pending')).mockResolvedValue(receipt('0.15'))
    const view = render(<StatsLine {...props(source)} loadBilling={loadBilling} />)
    await act(async () => { await Promise.resolve() })
    await act(async () => { await vi.advanceTimersByTimeAsync(3_000) })
    expect(loadBilling).toHaveBeenCalledTimes(3)
    expect(billingStores.get(source)?.getSnapshot().turnCosts).toEqual({ '1': '0.15' })
    view.unmount()
    await act(async () => { await vi.advanceTimersByTimeAsync(30_000) })
    expect(loadBilling).toHaveBeenCalledTimes(3)
  })

  it('ignores a receipt that arrives after its conversation unmounts', async () => {
    const { source } = makeSource({ running: true })
    let finish!: (value: ReturnType<typeof receipt>) => void
    const loadBilling = vi.fn(() => new Promise<ReturnType<typeof receipt>>(resolve => { finish = resolve }))
    const view = render(<StatsLine {...props(source)} loadBilling={loadBilling as StatsLineProps['loadBilling']} />)
    view.unmount()
    await act(async () => { finish(receipt('99')) })
    expect(billingStores.get(source)?.getSnapshot().summary).toBeUndefined()
  })

  it('does not reload billing for partial text frames', async () => {
    const { source, set } = makeSource({ nodes: [assistant(1, 1)], running: true })
    const loadBilling = vi.fn().mockResolvedValue(receipt('0.1'))
    render(<StatsLine {...props(source)} loadBilling={loadBilling} />)
    await waitFor(() => expect(loadBilling).toHaveBeenCalledOnce())
    act(() => set({ partial: { turn: 1, step: 2, blocks: [{ kind: 'text', text: 'a' }] } }))
    act(() => set({ partial: { turn: 1, step: 2, blocks: [{ kind: 'text', text: 'ab' }] } }))
    expect(loadBilling).toHaveBeenCalledOnce()
  })

  it('computes context occupancy only when both a numerator and capacity are known', () => {
    // The projected figure wins: it is the provider sample carried forward over
    // the surface's movement, so a compaction shows without waiting a request.
    expect(contextOccupancy({ pressureTokens: 32_000, projectedTokens: 6_000, contextWindow: 128_000 }))
      .toEqual({ percent: 5, usedTokens: 6_000, contextWindow: 128_000 })
    // A log whose projection predates the field still reads its bare sample.
    expect(contextOccupancy({ pressureTokens: 32_000, contextWindow: 128_000 }))
      .toEqual({ percent: 25, usedTokens: 32_000, contextWindow: 128_000 })
    // A numerator without capacity has no denominator; capacity without a
    // provider sample has no numerator yet, rather than a synthetic 0%.
    expect(contextOccupancy({ pressureTokens: 32_000 })).toBeNull()
    expect(contextOccupancy({ contextWindow: 128_000 })).toBeNull()
    expect(contextOccupancy(undefined)).toBeNull()
    // Capacity and the sample are independent last-wins fields, so a model
    // switch can pair a smaller new window with the previous route's prompt.
    expect(contextOccupancy({ pressureTokens: 300_000, contextWindow: 128_000 })?.percent).toBe(100)
  })

})
