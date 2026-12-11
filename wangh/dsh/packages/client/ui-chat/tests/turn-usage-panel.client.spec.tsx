// @vitest-environment jsdom

import { afterEach, describe, expect, it } from 'vitest'
import { cleanup, fireEvent, render } from '@testing-library/react'
import { allowAllAccess, contextMenuHook, makeTranslate, responsiveHooks, themeHooks } from '@deepseek-ai/dsh-client-test-runtime'
import type { StandardPropsOf } from '@deepseek-ai/dsh-client-ui-slots/client'
import type { SessionId } from '@deepseek-ai/dsh-session/types'
import { en as commonEn } from '@deepseek-ai/dsh-client-locale/src/locales/en.ts'
import { zh as commonZh } from '@deepseek-ai/dsh-client-locale/src/locales/zh.ts'
import { TurnTimePanel, TurnUsagePanel } from '../src/client/chat/TurnUsagePanel.tsx'
import { TurnUsageMetric } from '../src/client/chat/TurnUsageMetric.tsx'
import type { UseBilling } from '../src/client/contract/slots.ts'
import type { TurnTokenUsage } from '../src/client/contract/chat-nodes.ts'
import { en, zh } from '../src/client/locale.ts'

const t = makeTranslate(en, commonEn)
const unused = (): never => { throw new Error('Turn usage does not consume this framework hook') }
const standard: StandardPropsOf<'conversation.chat.turnUsage'> = {
  ...allowAllAccess, ...responsiveHooks(), ...themeHooks(), useContextMenu: contextMenuHook(),
  sessionId: 'turn-usage-session' as SessionId, useSession: unused, useProjection: unused,
  useConversation: unused, useInput: unused, useBilling: selector => selector(undefined),
  useChat: unused, useTrajectory: unused, usePanelInfo: unused, useSessions: unused,
  useSessionStatus: unused, useSessionRetainInfo: unused, useResource: unused, useWorkspaces: unused,
  inputActions: { captureInsertion: unused, insertText: unused, insertQuote: unused, setDraft: unused, persistDraft: unused,
    addAttachments: unused, removeAttachment: unused, pruneAttachments: unused, submit: unused },
}

afterEach(cleanup)

describe('TurnUsagePanel', () => {
  it.each([
    { translate: t, title: 'Turn usage', cached: 'Cached input', hidden: 'Cache write' },
    { translate: makeTranslate(zh, commonZh), title: '本轮用量', cached: '缓存读取', hidden: '缓存写入' },
  ])('hides $hidden while retaining total and cached input', ({ translate, title, cached, hidden }) => {
    const view = render(<TurnUsagePanel usage={{ uncachedInputTokens: 10, cacheReadTokens: 90,
      cacheWriteTokens: 100, outputTokens: 7, totalTokens: 207 }} t={translate} />)
    fireEvent.click(view.getByRole('button'))
    const dialog = view.getByRole('dialog')
    expect(dialog.firstChild?.textContent).toBe(`${title}207 toks`)
    expect(dialog.textContent).toContain(`${cached}90 toks`)
    expect(dialog.textContent).not.toContain(hidden)
    expect(dialog.textContent).toContain('45%')
  })

  it.each([undefined, 0, 2])('uses settled receipt reasoning %s instead of coincident native output detail', (reasoningTokens) => {
    const receipt = { uncachedInputTokens: 5, cacheReadTokens: 5, cacheWriteTokens: 0, outputTokens: 4,
      totalTokens: 14, ...(reasoningTokens === undefined ? {} : { reasoningTokens }) }
    const useBilling: UseBilling = selector => selector({ state: 'settled', turn: 1, turnCost: '0.01',
      turnCosts: { '1': '0.01' }, turnUsages: { '1': receipt }, conversationCost: '0.01', currency: 'CNY' })
    const view = render(<TurnUsageMetric {...standard} turn={1} usage={{ uncachedInputTokens: 7, outputTokens: 4,
      reasoningTokens: 3, totalTokens: 11 }} useBilling={useBilling} t={t} />)
    expect(view.getByRole('button').textContent).toBe('Usage 14 toks')
    fireEvent.click(view.getByRole('button'))
    const output = view.getByRole('dialog').textContent
    if (reasoningTokens === undefined) expect(output).not.toContain('reasoning')
    else expect(output).toContain(`Output4 toks (${reasoningTokens} toks reasoning)`)
  })
  it('shows an icon-and-total pill and opens the usage dialog on click', () => {
    const usage: TurnTokenUsage = {
      uncachedInputTokens: 5_060,
      cacheReadTokens: 4_940,
      cacheWriteTokens: 0,
      outputTokens: 5_800,
      reasoningTokens: 42,
      totalTokens: 15_800,
      routes: [{ provider: 'deepseek', model: 'deepseek-chat' }],
    }
    const view = render(<TurnUsagePanel usage={usage} t={t} />)

    const trigger = view.getByRole('button')
    expect(trigger.textContent).toBe('Usage 15.8K toks')
    expect(trigger.querySelector('svg')).not.toBeNull()
    expect(trigger.getAttribute('aria-haspopup')).toBe('dialog')
    expect(trigger.getAttribute('aria-expanded')).toBe('false')
    expect(view.queryByRole('dialog')).toBeNull()

    fireEvent.click(trigger)
    expect(trigger.getAttribute('aria-expanded')).toBe('true')
    const dialog = view.getByRole('dialog')
    expect(dialog.getAttribute('aria-label')).toBe('Turn usage')
    // Portaled out of the trigger's row, with a heading row carrying the total.
    expect(dialog.parentElement).toBe(document.body)
    expect(dialog.firstChild?.textContent).toBe('Turn usage15.8K toks')
    const details = dialog.querySelector('[data-turn-usage-details]') as HTMLElement
    expect(details).toBeTruthy()
    expect(details.textContent).toContain('Modeldeepseek-chat')
    expect(details.textContent).toContain('Cache hit49.4%')
    expect(details.textContent).toContain('Uncached input5.1K toks')
    expect(details.textContent).toContain('Cached input4.9K toks')
    expect(details.textContent).not.toContain('Cache write')
    expect(details.textContent).toContain('Output5.8K toks (42 toks reasoning)')
    expect(details.textContent).not.toContain('Total')
  })

  it('omits unavailable optional facts instead of inventing values', () => {
    const usage: TurnTokenUsage = {
      uncachedInputTokens: 120,
      outputTokens: 30,
      totalTokens: 150,
    }
    const view = render(<TurnUsagePanel usage={usage} t={t} />)

    const trigger = view.getByRole('button')
    expect(trigger.textContent).toBe('Usage 150 toks')
    fireEvent.click(trigger)
    expect(view.queryByText('Model')).toBeNull()
    expect(view.queryByText('Cache hit')).toBeNull()
    expect(view.queryByText('Cached input')).toBeNull()
    expect(view.queryByText('Cache write')).toBeNull()
    expect(view.queryByText(/reasoning/)).toBeNull()
  })

  it('keeps a partial cache hit below 100 in the dialog and closes on Escape or outside pointerdown', () => {
    const usage: TurnTokenUsage = {
      uncachedInputTokens: 1,
      cacheReadTokens: 999,
      outputTokens: 100,
      totalTokens: 1_100,
    }
    const view = render(<TurnUsagePanel usage={usage} t={t} />)
    const trigger = view.getByRole('button')
    // The pill carries the compact total; cache-hit rate and token
    // counts stay in the dialog.
    expect(trigger.textContent).toBe('Usage 1.1K toks')

    fireEvent.click(trigger)
    const dialog = view.getByRole('dialog')
    expect(dialog.textContent).toContain('Cache hit99.9%')
    fireEvent.keyDown(document, { key: 'Escape' })
    expect(view.queryByRole('dialog')).toBeNull()
    expect(trigger.getAttribute('aria-expanded')).toBe('false')

    fireEvent.click(trigger)
    // A pointerdown inside the panel keeps it open; one outside closes it.
    fireEvent.pointerDown(view.getByRole('dialog'))
    expect(view.queryByRole('dialog')).toBeTruthy()
    fireEvent.pointerDown(document.body)
    expect(view.queryByRole('dialog')).toBeNull()
  })

  it('closes on an outside click without pointerdown, as keyboard activation elsewhere fires', () => {
    const view = render(<TurnUsagePanel usage={{ uncachedInputTokens: 1, outputTokens: 1, totalTokens: 2 }} t={t} />)
    fireEvent.click(view.getByRole('button'))
    fireEvent.click(view.getByRole('dialog'))
    expect(view.queryByRole('dialog')).toBeTruthy()
    fireEvent.click(document.body)
    expect(view.queryByRole('dialog')).toBeNull()
  })
})

describe('TurnTimePanel tool counts', () => {
  it('combines web search and fetch under their shared visible label', () => {
    const translate = makeTranslate(zh, commonZh)
    const view = render(<TurnTimePanel runMs={33_000} t={translate} toolUsage={{ calls: 5, failed: 0, unfinished: 0,
      durationMs: 12_000, tools: [
        { name: 'web_search', calls: 1 }, { name: 'run_command', calls: 1 }, { name: 'web_fetch', calls: 3 },
      ] }} />)
    fireEvent.click(view.getByRole('button'))
    const details = view.getByRole('dialog').querySelector('[data-turn-time-details]')
    expect(details?.textContent).toContain('联网搜索4')
    expect(details?.textContent).toContain('运行命令1')
    expect(details?.textContent).not.toContain('联网搜索1')
    expect(details?.textContent).not.toContain('联网搜索3')
  })
})

 it.each([[zh, commonZh, '读取图片', '用时 1分38秒'], [en, commonEn, 'Read image', 'Time 1m 38s']])('localizes image tools and the time trigger', (dictionary, common, label, duration) => {
  const view = render(<TurnTimePanel runMs={98_000} t={makeTranslate(dictionary, common)} toolUsage={{ calls: 4, failed: 0, unfinished: 0,
    durationMs: 13_000, tools: [{ name: 'read_image', calls: 4 }] }} />)
  expect(view.getByRole('button').textContent).toBe(duration)
  fireEvent.click(view.getByRole('button'))
  expect(view.getByRole('dialog').textContent).toContain(label)
  expect(view.getByRole('dialog').textContent).not.toContain('read_image')
 })
