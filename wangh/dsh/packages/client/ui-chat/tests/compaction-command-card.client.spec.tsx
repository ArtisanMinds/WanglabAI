// @vitest-environment jsdom
import { act, cleanup, fireEvent, render } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { makeTranslate } from '@deepseek-ai/dsh-client-test-runtime'
import { brandString } from '@deepseek-ai/dsh-brand'
import type { CommandId } from '@deepseek-ai/dsh-commands/types'
import { IconCompactOutlineRegular } from '@deepseek-ai/dsh-client-ui-primitives/client'
import type { CommandNode } from '@deepseek-ai/dsh-client-ui-conversation/client'
import { CompactionCommandCard } from '../src/client/chat/CompactionCommandCard.tsx'
import { en, zh } from '../src/client/locale.ts'

beforeEach(() => { vi.useFakeTimers(); vi.setSystemTime(5_000) })
afterEach(() => { cleanup(); vi.useRealTimers(); vi.restoreAllMocks() })

function command(outcome: CommandNode['outcome']): CommandNode {
  return { kind: 'command', seq: 1, time: 1_000, commandId: brandString<CommandId>('compact-test'), name: 'compact', args: '', outcome }
}

const expectedResults = [
  ['Usage: /compact (no arguments)', 'message.compaction.usage', 'error'],
  ['No compactable history yet.', 'message.compaction.empty', 'success'],
  ['Compaction cancelled.', 'message.compaction.cancelled', 'error'],
  ['Compaction is unavailable because this process has an active compaction, or the agent is not idle.', 'message.compaction.busy', 'error'],
  ['The history selected for compaction changed before it could be replaced. The attempt is recorded in the session log.', 'message.compaction.changed', 'error'],
  ['Compaction could not produce a useful summary. The attempt is recorded in the session log.', 'message.compaction.failed', 'error'],
  ['Compaction did not finish cleanly; some session history may have changed. Inspect the current session state before retrying.', 'message.compaction.commitFailed', 'error'],
  ['Compaction finished, but the session could not be saved.', 'message.compaction.saveFailed', 'error'],
] as const

describe.each([['zh', zh], ['en', en]] as const)('manual compaction in %s', (_locale, dictionary) => {
  const t = makeTranslate(dictionary)

  it.each(expectedResults)('localizes the recorded result %s without rewriting it', (text, key, kind) => {
    const outcome = Object.freeze({ kind, text })
    const node = Object.freeze(command(outcome))
    const view = render(<CompactionCommandCard openCompaction={undefined} node={node} t={t} />)
    expect(view.getByText(t(key))).toBeTruthy()
    expect(view.getByText(t('message.compaction.commandTitle'))).toBeTruthy()
    expect(view.container.querySelector('[data-state="running"]')).toBeNull()
    expect(view.container.querySelector(`[data-state="${kind === 'error' ? 'error' : 'ok'}"]`)).not.toBeNull()
    const expectedIcon = render(<IconCompactOutlineRegular size={14} />)
    expect(view.container.querySelector('svg path')?.getAttribute('d'))
      .toBe(expectedIcon.container.querySelector('svg path')?.getAttribute('d'))
    expect(node.outcome).toBe(outcome)
    expect(outcome.text).toBe(text)
  })

  it('settles failed attempts, resumes on retry, and ends with one localized checkpoint', () => {
    const view = render(<CompactionCommandCard openCompaction={undefined} node={command(null)} t={t} />)
    expect(view.getByRole('status').textContent).toBe(t('message.compaction.running'))
    expect(view.getByText(t('message.compaction.runningFor', { duration: t('duration.compactSeconds', { seconds: 4 }) }))).toBeTruthy()
    act(() => { vi.advanceTimersByTime(2_000) })
    expect(view.getByText(t('message.compaction.runningFor', { duration: t('duration.compactSeconds', { seconds: 6 }) }))).toBeTruthy()
    view.rerender(<CompactionCommandCard openCompaction={undefined} node={command({ kind: 'error', text: 'Compaction could not produce a useful summary. The attempt is recorded in the session log.' })} t={t} />)
    expect(view.queryByRole('status')).toBeNull()
    expect(vi.getTimerCount()).toBe(0)
    expect(view.getByText(t('message.compaction.failed'))).toBeTruthy()
    view.rerender(<CompactionCommandCard openCompaction={undefined} node={command(null)} t={t} />)
    expect(view.getByRole('status').textContent).toBe(t('message.compaction.running'))
    view.rerender(<CompactionCommandCard openCompaction={undefined} node={command({ kind: 'success' })} t={t} compaction={{
      kind: 'compaction', seq: 2, time: 2_000, summaryEventSeq: 2,
      shadowedItemCount: 16, shadowedTokenCount: 11_309,
    }} />)
    expect(view.queryByRole('status')).toBeNull()
    expect(vi.getTimerCount()).toBe(0)
    expect(view.getAllByText(t('message.compaction.commandTitle'))).toHaveLength(1)
    expect(view.getByText(t('message.compaction.completed', { items: 16, tokens: 11_309 }))).toBeTruthy()
  })

  it('retains an unrecognized multiline diagnostic in the shared disclosure', () => {
    const text = 'Custom compaction diagnostic\nprovider returned an unexpected response'
    const view = render(<CompactionCommandCard openCompaction={undefined} node={command({ kind: 'error', text })} t={t} />)
    expect(view.getByRole('button').textContent).toContain(text)
    expect(view.getByRole('button').getAttribute('aria-expanded')).toBe('false')
    fireEvent.click(view.getByRole('button'))
    expect(view.container.querySelector('pre')?.textContent).toBe(text)
  })

  it('keeps a save failure visible beside a landed checkpoint without claiming success', () => {
    const view = render(<CompactionCommandCard openCompaction={undefined} node={command({
      kind: 'error', text: 'Compaction finished, but the session could not be saved.',
    })} t={t} compaction={{
      kind: 'compaction', seq: 2, time: 2_000, summaryEventSeq: 2,
      shadowedItemCount: 16, shadowedTokenCount: 11_309,
    }} />)
    expect(view.getByText(t('message.compaction.saveFailed'))).toBeTruthy()
    expect(view.queryByText(t('message.compaction.completed', { items: 16, tokens: 11_309 }))).toBeNull()
    expect(view.container.querySelector('[data-state="error"]')).not.toBeNull()
    expect(view.getByRole('button')).toHaveProperty('disabled', true)
    expect(view.container.querySelector('[class*="compactionBody"]')).toBeNull()
    expect(view.queryByRole('status')).toBeNull()
  })
})

it('updates a text-only recorded outcome when the UI language changes', () => {
  const outcome = Object.freeze({ kind: 'error' as const, text: 'Compaction cancelled.' })
  const node = Object.freeze(command(outcome))
  const view = render(<CompactionCommandCard openCompaction={undefined} node={node} t={makeTranslate(zh)} />)
  expect(view.getByText(zh['message.compaction.cancelled'])).toBeTruthy()
  view.rerender(<CompactionCommandCard openCompaction={undefined} node={node} t={makeTranslate(en)} />)
  expect(view.getByText(en['message.compaction.cancelled'])).toBeTruthy()
  expect(view.queryByText(zh['message.compaction.cancelled'])).toBeNull()
  expect(outcome.text).toBe('Compaction cancelled.')
})
