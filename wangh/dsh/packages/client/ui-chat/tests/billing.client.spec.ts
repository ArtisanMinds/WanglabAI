// @vitest-environment jsdom
import { afterEach, describe, expect, it, vi } from 'vitest'
import { MutableSessionEventSource, type SessionBinding } from '@deepseek-ai/dsh-api-session-controller/client'
import { SessionSeq } from '@deepseek-ai/dsh-session/types'
import { BillingSource, billingSummary, stableBillingSummary } from '../src/client/billing.ts'
afterEach(() => { vi.useRealTimers(); vi.unstubAllGlobals(); document.querySelector('base')?.remove() })
const receipt = (cost = '1.05') => ({ state: 'pending', turn: 0, active: false, turnCost: cost,
  turnCosts: { '0': cost }, conversationCost: cost, currency: 'CNY',
  modelCosts: { 'model-a': cost },
  turnUsages: { '0': { uncachedInputTokens: 1, cacheReadTokens: 9, cacheWriteTokens: 2, outputTokens: 3, totalTokens: 15 } },
  turnOptions: { '0': { model: 'model-a', reasoningEffort: 'high' } },
})
const binding = (): Pick<SessionBinding, 'eventSource'> => ({ eventSource: new MutableSessionEventSource() })
function subscribedSource(binding: Pick<SessionBinding, 'eventSource'>): BillingSource {
  const source = new BillingSource(binding)
  source.subscribe(() => {})
  return source
}
function embedded() {
  vi.stubGlobal('__DSH_EMBEDDED__', true); vi.stubGlobal('__DSH_STORAGE_NAMESPACE__', 'account-a')
  const base = document.createElement('base'); base.href = 'http://localhost/chats/a/'; document.head.append(base)
  return base
}
describe('receipt statistics', () => {
  it('preserves tool receipt amounts and counts without adding their cost to the total', () => {
    const toolUsage = {
      'deepseek-search': { successfulRequests: 2, totalCost: '0.025' },
      'deepseek-fetch': { successfulRequests: 1, totalCost: '0.0125' },
    }
    const summary = billingSummary({ ...receipt('1.0875'), toolUsage })
    expect(summary).toMatchObject({ toolUsage, conversationCost: '1.0875' })
    expect(billingSummary(receipt())).not.toHaveProperty('toolUsage')
  })
  it.each([
    null, [], { unknown: { successfulRequests: 1, totalCost: '1' } },
    { 'deepseek-search': null },
    ...[-1, 1.5, Number.MAX_SAFE_INTEGER + 1, '2'].map(successfulRequests => ({ 'deepseek-search': { successfulRequests, totalCost: '0.0125' } })),
    ...['', '-1', 'NaN', 1].map(totalCost => ({ 'deepseek-fetch': { successfulRequests: 1, totalCost } })),
  ])('rejects malformed tool receipt detail %j', (toolUsage) => {
    expect(() => billingSummary({ ...receipt(), toolUsage })).toThrow('Invalid billing response')
  })
  it('publishes changed tool receipts while reusing unchanged leaves', () => {
    const snapshot = (count: number) => billingSummary({ ...receipt(), toolUsage: {
      'deepseek-search': { successfulRequests: count, totalCost: '0.025' },
      'deepseek-fetch': { successfulRequests: 1, totalCost: '0.0125' },
    } })
    const before = snapshot(1)
    const after = stableBillingSummary(snapshot(2), before)
    if (before.state === 'empty' || after.state === 'empty') throw new Error('missing receipt')
    expect(after).not.toBe(before)
    expect(after.toolUsage?.['deepseek-search']).not.toBe(before.toolUsage?.['deepseek-search'])
    expect(after.toolUsage?.['deepseek-fetch']).toBe(before.toolUsage?.['deepseek-fetch'])
    expect(stableBillingSummary(snapshot(2), after)).toBe(after)
    expect(stableBillingSummary(billingSummary(receipt()), after)).not.toHaveProperty('toolUsage')
  })

  it.each([undefined, 0, 2])('preserves optional settled reasoning %s without adding it to total', (reasoningTokens) => {
    const turn = { ...receipt().turnUsages['0'], ...(reasoningTokens === undefined ? {} : { reasoningTokens }) }
    const value = billingSummary({ ...receipt(), turnUsages: { '0': turn }, conversationUsage: turn })
    if (value.state === 'empty') throw new Error('missing receipt')
    expect(value.turnUsages?.['0']).toEqual(turn)
    expect(value.conversationUsage).toEqual(turn)
    expect(value.conversationUsage?.totalTokens).toBe(15)
  })
  it.each([-1, 1.5, 4, NaN])('refuses an invalid receipt reasoning subset %s', (reasoningTokens) => {
    expect(() => billingSummary({ ...receipt(), turnUsages: {
      '0': { ...receipt().turnUsages['0'], reasoningTokens },
    } })).toThrow('Invalid billing response')
  })
  it('publishes changed reasoning detail while reusing unchanged receipt leaves', () => {
    const summary = (reasoningTokens: number) => billingSummary({ ...receipt(), turnUsages: {
      '0': { ...receipt().turnUsages['0'], reasoningTokens },
    } })
    const before = summary(1)
    const after = stableBillingSummary(summary(2), before)
    expect(after).not.toBe(before)
    if (after.state === 'empty' || before.state === 'empty') throw new Error('missing receipt')
    expect(after.turnUsages?.['0']).not.toBe(before.turnUsages?.['0'])
    expect(stableBillingSummary(summary(2), after)).toBe(after)
  })
  it('uses upstream totals and reuses unaffected turn leaves across settlement', () => {
    const before = billingSummary(receipt())
    const after = stableBillingSummary(billingSummary({ ...receipt('2.10'), state: 'settled' }), before)
    expect(after.state).toBe('settled')
    if (after.state === 'empty' || before.state === 'empty') throw new Error('missing receipt')
    expect(after.turnCost).toBe('2.10')
    expect(after.modelCosts).toEqual({ 'model-a': '2.10' })
    expect(after.turnUsages?.['0']).toBe(before.turnUsages?.['0'])
    expect(after.turnOptions?.['0']).toBe(before.turnOptions?.['0'])
    expect(stableBillingSummary(billingSummary({ ...receipt('2.10'), state: 'settled' }), after)).toBe(after)
  })
  it('rejects malformed per-model receipt amounts', () => {
    expect(() => billingSummary({ ...receipt(), modelCosts: { 'model-a': 'NaN' } })).toThrow('Invalid billing response')
    expect(() => billingSummary({ ...receipt(), modelCosts: { 'model-a': '-1' } })).toThrow('Invalid billing response')
  })
  it('reads only while a viewer subscribes and refreshes retained receipts on return', async () => {
    vi.useFakeTimers(); embedded()
    const fetch = vi.fn(async () => new Response(JSON.stringify(receipt())))
    vi.stubGlobal('fetch', fetch)
    const eventSource = new MutableSessionEventSource()
    const source = new BillingSource({ eventSource })
    try {
      await vi.advanceTimersByTimeAsync(60_000)
      expect(fetch).not.toHaveBeenCalled()
      const leave = source.subscribe(() => {})
      await vi.advanceTimersByTimeAsync(0)
      const retained = source.getSnapshot()
      expect(retained).toMatchObject({ state: 'pending', turnCost: '1.05' })
      leave(); leave()
      expect(vi.getTimerCount()).toBe(0)
      eventSource.append({ type: 'event', event: { type: 'turn/end', seq: SessionSeq(1), time: 1,
        data: { turn: 1, reason: { kind: 'completed' } } } })
      await vi.advanceTimersByTimeAsync(1_200_000)
      expect(fetch).toHaveBeenCalledOnce()
      expect(source.getSnapshot()).toBe(retained)
      fetch.mockImplementation(async () => new Response(JSON.stringify({ ...receipt('2.10'), state: 'settled' })))
      const leaveAgain = source.subscribe(() => {})
      expect(source.getSnapshot()).toBe(retained)
      await vi.advanceTimersByTimeAsync(0)
      expect(fetch).toHaveBeenCalledTimes(2)
      expect(source.getSnapshot()).toMatchObject({ state: 'settled', turnCost: '2.10' })
      leaveAgain()
    } finally { source.dispose() }
  })
  it('keeps the shared reader until its last viewer leaves', async () => {
    vi.useFakeTimers(); embedded()
    const fetch = vi.fn(async () => new Response(JSON.stringify(receipt())))
    vi.stubGlobal('fetch', fetch)
    const source = new BillingSource(binding())
    try {
      const leaveFirst = source.subscribe(() => {})
      const leaveLast = source.subscribe(() => {})
      await vi.advanceTimersByTimeAsync(0)
      expect(fetch).toHaveBeenCalledOnce()
      leaveFirst()
      await vi.advanceTimersByTimeAsync(6000)
      expect(fetch).toHaveBeenCalledTimes(2)
      leaveLast()
      await vi.advanceTimersByTimeAsync(60_000)
      expect(fetch).toHaveBeenCalledTimes(2)
      expect(vi.getTimerCount()).toBe(0)
    } finally { source.dispose() }
  })
  it('parks a failed read after its last viewer leaves and permits an explicit return', async () => {
    vi.useFakeTimers(); embedded()
    vi.spyOn(console, 'warn').mockImplementation(() => {})
    const fetch = vi.fn(async () => new Response('{}', { status: 503 }))
    vi.stubGlobal('fetch', fetch)
    const source = new BillingSource(binding())
    try {
      const leave = source.subscribe(() => {})
      await vi.advanceTimersByTimeAsync(0)
      leave()
      await vi.advanceTimersByTimeAsync(1_200_000)
      expect(fetch).toHaveBeenCalledOnce()
      expect(vi.getTimerCount()).toBe(0)
      fetch.mockImplementation(async () => new Response(JSON.stringify({ ...receipt(), state: 'settled' })))
      source.subscribe(() => {})
      await vi.advanceTimersByTimeAsync(0)
      expect(fetch).toHaveBeenCalledTimes(2)
      expect(source.getSnapshot()).toMatchObject({ state: 'settled' })
    } finally { source.dispose(); vi.restoreAllMocks() }
  })
  it.each([false, true])('handles a returning viewer during a pending read: %s', async (returnBeforeResponse) => {
    vi.useFakeTimers(); embedded()
    const responses: Array<(response: Response) => void> = []
    const fetch = vi.fn(() => new Promise<Response>(resolve => { responses.push(resolve) }))
    vi.stubGlobal('fetch', fetch)
    const eventSource = new MutableSessionEventSource()
    const source = new BillingSource({ eventSource })
    try {
      const leave = source.subscribe(() => {})
      leave()
      eventSource.append({ type: 'event', event: { type: 'turn/end', seq: SessionSeq(1), time: 1,
        data: { turn: 1, reason: { kind: 'completed' } } } })
      if (returnBeforeResponse) source.subscribe(() => {})
      await vi.advanceTimersByTimeAsync(60_000)
      expect(fetch).toHaveBeenCalledOnce()
      responses[0]!(new Response(JSON.stringify(receipt())))
      await vi.advanceTimersByTimeAsync(0)
      if (!returnBeforeResponse) {
        expect(vi.getTimerCount()).toBe(0)
        source.subscribe(() => {})
      }
      expect(fetch).toHaveBeenCalledTimes(2)
      responses[1]!(new Response(JSON.stringify({ ...receipt('2.10'), state: 'settled' })))
      await vi.advanceTimersByTimeAsync(0)
      expect(source.getSnapshot()).toMatchObject({ state: 'settled', turnCost: '2.10' })
      expect(vi.getTimerCount()).toBe(0)
      source.dispose()
      source.subscribe(() => {})
      await vi.advanceTimersByTimeAsync(60_000)
      expect(fetch).toHaveBeenCalledTimes(2)
    } finally { source.dispose() }
  })
  it('answers a viewer that remounts during the first read with that read', async () => {
    vi.useFakeTimers(); embedded()
    const response = Promise.withResolvers<Response>()
    const fetch = vi.fn(() => response.promise); vi.stubGlobal('fetch', fetch)
    const source = new BillingSource(binding())
    try {
      source.subscribe(() => {})()
      source.subscribe(() => {})
      response.resolve(new Response(JSON.stringify({ ...receipt(), state: 'settled' })))
      await vi.advanceTimersByTimeAsync(60_000)
      expect(fetch).toHaveBeenCalledOnce()
      expect(source.getSnapshot()).toMatchObject({ state: 'settled' })
      expect(vi.getTimerCount()).toBe(0)
    } finally { source.dispose() }
  })
  it('backs off late receipts and prevents overlapping reads', async () => {
    vi.useFakeTimers(); embedded()
    let settle: ((response: Response) => void) | undefined
    const fetch = vi.fn(() => new Promise<Response>(resolve => { settle = resolve })); vi.stubGlobal('fetch', fetch)
    const source = subscribedSource(binding())
    try {
      await vi.advanceTimersByTimeAsync(60_000); expect(fetch).toHaveBeenCalledTimes(1)
      settle!(new Response(JSON.stringify(receipt())))
      await vi.advanceTimersByTimeAsync(0)
      await vi.advanceTimersByTimeAsync(5999); expect(fetch).toHaveBeenCalledTimes(1)
      await vi.advanceTimersByTimeAsync(1); expect(fetch).toHaveBeenCalledTimes(2)
    } finally { source.dispose() }
  })
  it('backs off unchanged active receipts but immediately refreshes completed steps', async () => {
    vi.useFakeTimers(); embedded()
    const fetch = vi.fn(async () => new Response(JSON.stringify({ ...receipt(), active: true })))
    vi.stubGlobal('fetch', fetch)
    const eventSource = new MutableSessionEventSource()
    const source = subscribedSource({ eventSource })
    try {
      await vi.advanceTimersByTimeAsync(300_000)
      expect(fetch.mock.calls.length).toBeLessThanOrEqual(14)
      const before = fetch.mock.calls.length
      fetch.mockImplementation(async () => new Response(JSON.stringify({ ...receipt('2.10'), active: true })))
      eventSource.append({ type: 'event', event: { type: 'step/end', seq: SessionSeq(1), time: 1, data: { turn: 1, step: 1 } } })
      await vi.advanceTimersByTimeAsync(0)
      expect(fetch).toHaveBeenCalledTimes(before + 1)
      expect(source.getSnapshot()).toMatchObject({ turnCost: '2.10' })
      await vi.advanceTimersByTimeAsync(3000)
      expect(fetch).toHaveBeenCalledTimes(before + 2)
    } finally { source.dispose() }
  })
  it('briefly follows pending settlement after a turn ends and stops once the receipt settles', async () => {
    vi.useFakeTimers(); embedded()
    const started = Date.now()
    const fetch = vi.fn(async () => new Response(JSON.stringify(Date.now() - started >= 2500
      ? { ...receipt('2.10'), state: 'settled' } : receipt())))
    vi.stubGlobal('fetch', fetch)
    const eventSource = new MutableSessionEventSource()
    const source = subscribedSource({ eventSource })
    try {
      await vi.advanceTimersByTimeAsync(0)
      eventSource.append({ type: 'event', event: { type: 'turn/end', seq: SessionSeq(1), time: 1,
        data: { turn: 1, reason: { kind: 'completed' } } } })
      await vi.advanceTimersByTimeAsync(0)
      expect(fetch).toHaveBeenCalledTimes(2)
      await vi.advanceTimersByTimeAsync(2000)
      expect(source.getSnapshot()).toMatchObject({ state: 'pending', turnCost: '1.05' })
      await vi.advanceTimersByTimeAsync(1000)
      expect(fetch).toHaveBeenCalledTimes(5)
      expect(source.getSnapshot()).toMatchObject({ state: 'settled', turnCost: '2.10' })
      await vi.advanceTimersByTimeAsync(60_000)
      expect(fetch).toHaveBeenCalledTimes(5)
      expect(vi.getTimerCount()).toBe(0)
    } finally { source.dispose() }
  })
  it('bounds post-turn settlement reads and does not restart the short window for late step events', async () => {
    vi.useFakeTimers(); embedded()
    const fetch = vi.fn(async () => new Response(JSON.stringify(receipt())))
    vi.stubGlobal('fetch', fetch)
    const eventSource = new MutableSessionEventSource()
    const source = subscribedSource({ eventSource })
    try {
      await vi.advanceTimersByTimeAsync(0)
      eventSource.append({ type: 'event', event: { type: 'turn/end', seq: SessionSeq(1), time: 1,
        data: { turn: 1, reason: { kind: 'completed' } } } })
      await vi.advanceTimersByTimeAsync(6000)
      expect(fetch).toHaveBeenCalledTimes(8)
      await vi.advanceTimersByTimeAsync(1000)
      expect(fetch).toHaveBeenCalledTimes(8)
      eventSource.append({ type: 'event', event: { type: 'step/end', seq: SessionSeq(2), time: 2,
        data: { turn: 1, step: 1 } } })
      await vi.advanceTimersByTimeAsync(0)
      expect(fetch).toHaveBeenCalledTimes(9)
      await vi.advanceTimersByTimeAsync(5999)
      expect(fetch).toHaveBeenCalledTimes(9)
      await vi.advanceTimersByTimeAsync(1)
      expect(fetch).toHaveBeenCalledTimes(10)
    } finally { source.dispose() }
  })
  it('keeps one receipt request in flight when a terminal event arrives during a slow read', async () => {
    vi.useFakeTimers(); embedded()
    const responses: Array<(response: Response) => void> = []
    const fetch = vi.fn(() => new Promise<Response>(resolve => { responses.push(resolve) }))
    vi.stubGlobal('fetch', fetch)
    const eventSource = new MutableSessionEventSource()
    const source = subscribedSource({ eventSource })
    try {
      eventSource.append({ type: 'event', event: { type: 'turn/end', seq: SessionSeq(1), time: 1,
        data: { turn: 1, reason: { kind: 'completed' } } } })
      await vi.advanceTimersByTimeAsync(10_000)
      expect(fetch).toHaveBeenCalledTimes(1)
      const resolvePending = responses[0]
      if (resolvePending === undefined) throw new Error('Missing pending receipt request')
      resolvePending(new Response(JSON.stringify(receipt())))
      await vi.advanceTimersByTimeAsync(0)
      expect(fetch).toHaveBeenCalledTimes(2)
      await vi.advanceTimersByTimeAsync(60_000)
      expect(fetch).toHaveBeenCalledTimes(2)
      const resolveSettled = responses[1]
      if (resolveSettled === undefined) throw new Error('Missing settled receipt request')
      resolveSettled(new Response(JSON.stringify({ ...receipt('2.10'), state: 'settled' })))
      await vi.advanceTimersByTimeAsync(0)
      expect(source.getSnapshot()).toMatchObject({ state: 'settled', turnCost: '2.10' })
      expect(vi.getTimerCount()).toBe(0)
    } finally { source.dispose() }
  })
  it.each(['conversation', 'account'])('does not follow the previous turn after switching %s', async (change) => {
    vi.useFakeTimers(); const base = embedded()
    const fetch = vi.fn(async () => new Response(JSON.stringify(receipt())))
    vi.stubGlobal('fetch', fetch)
    const eventSource = new MutableSessionEventSource()
    const source = subscribedSource({ eventSource })
    try {
      await vi.advanceTimersByTimeAsync(0)
      eventSource.append({ type: 'event', event: { type: 'turn/end', seq: SessionSeq(1), time: 1,
        data: { turn: 1, reason: { kind: 'completed' } } } })
      await vi.advanceTimersByTimeAsync(1000)
      expect(fetch).toHaveBeenCalledTimes(3)
      if (change === 'conversation') base.href = 'http://localhost/chats/b/'
      else vi.stubGlobal('__DSH_STORAGE_NAMESPACE__', 'account-b')
      await vi.advanceTimersByTimeAsync(60_000)
      expect(fetch).toHaveBeenCalledTimes(3)
      expect(vi.getTimerCount()).toBe(0)
    } finally { source.dispose() }
  })
  it.each(['conversation', 'account'])('ignores a late receipt after switching %s and cancels on disposal', async (change) => {
    vi.useFakeTimers(); const base = embedded()
    const response = Promise.withResolvers<Response>()
    const fetch = vi.fn(() => response.promise); vi.stubGlobal('fetch', fetch)
    const source = subscribedSource(binding())
    if (change === 'conversation') base.href = 'http://localhost/chats/b/'
    else vi.stubGlobal('__DSH_STORAGE_NAMESPACE__', 'account-b')
    response.resolve(new Response(JSON.stringify(receipt())))
    await vi.advanceTimersByTimeAsync(0)
    expect(source.getSnapshot()).toBeUndefined()
    await vi.advanceTimersByTimeAsync(60_000)
    expect(fetch).toHaveBeenCalledOnce()
    source.dispose()
    expect(vi.getTimerCount()).toBe(0)
  })
  it('stops repeated failures and refuses another conversation or account', async () => {
    vi.useFakeTimers(); const base = embedded()
    vi.spyOn(console, 'warn').mockImplementation(() => {})
    const fetch = vi.fn(async () => new Response('{}', { status: 503 })); vi.stubGlobal('fetch', fetch)
    const source = subscribedSource(binding())
    try {
      await vi.advanceTimersByTimeAsync(120_000); expect(fetch).toHaveBeenCalledTimes(4)
      base.href = 'http://localhost/chats/b/'
      source.subscribe(() => {})
      await vi.advanceTimersByTimeAsync(120_000); expect(fetch).toHaveBeenCalledTimes(4)
    } finally { source.dispose(); vi.restoreAllMocks() }
  })
})
