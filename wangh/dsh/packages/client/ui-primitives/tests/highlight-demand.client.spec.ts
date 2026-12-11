import { afterEach, expect, it, vi } from 'vitest'

const construction = vi.hoisted(() => ({ count: 0 }))

vi.mock('shiki/core', async (importOriginal) => {
  const actual = await importOriginal<typeof import('shiki/core')>()
  return {
    ...actual,
    createHighlighterCoreSync: (...args: Parameters<typeof actual.createHighlighterCoreSync>) => {
      construction.count += 1
      return actual.createHighlighterCoreSync(...args)
    },
  }
})

afterEach(() => { vi.useRealTimers() })

it('keeps a blank or prose-only client free of grammar initialization until code needs it', async () => {
  vi.useFakeTimers()
  const { grammarForHint, highlightLines, highlightToHtml } = await import('../src/client/markdown/highlight.ts')
  expect(grammarForHint('ts')).toBe('typescript')
  expect(highlightToHtml('Plain text', undefined)).toBeUndefined()
  expect(highlightLines('Unsupported code', 'unknown')).toBeUndefined()
  await vi.runOnlyPendingTimersAsync()
  expect(construction.count).toBe(0)

  expect(highlightToHtml('const answer: number = 42', 'typescript')).toContain('class="shiki css-variables"')
  expect(construction.count).toBe(1)
  expect(highlightLines('{"ready":true}', 'json')?.flat().map(span => span.text).join('')).toBe('{"ready":true}')
  expect(highlightToHtml('printf ready', 'shellscript')).toContain('class="shiki css-variables"')
  expect(construction.count).toBe(1)
})
