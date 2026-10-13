// @vitest-environment jsdom
/** HTML metadata stays available before the deferred renderer is requested. */
import { act, cleanup, render, screen } from '@testing-library/react'
import { afterEach, expect, it, vi } from 'vitest'
import { makeTranslate } from '@deepseek-ai/dsh-client-test-runtime'
import type { HtmlBodyProps } from '../src/client/html/HtmlBody.tsx'
import { htmlBodyDefinition } from '../src/client/html/index.ts'
import { LazyHtmlBody } from '../src/client/html/LazyHtmlBody.tsx'
import { en, zh } from '../src/client/html/locales.ts'

const loading = vi.hoisted(() => {
  let finish!: () => void
  const promise = new Promise<void>(resolve => { finish = resolve })
  return { promise, finish, requested: vi.fn(), received: vi.fn() }
})

vi.mock('../src/client/html/HtmlBody.tsx', async () => {
  loading.requested()
  await loading.promise
  return { HtmlBody: (props: HtmlBodyProps) => {
    loading.received(props)
    return <div data-testid="loaded-html-body" />
  } }
})

afterEach(() => { cleanup() })

it('requests HTML rendering only on mount and forwards the latest props after localized loading', async () => {
  expect(htmlBodyDefinition(() => en.title).extensions).toEqual(['html', 'htm'])
  expect(loading.requested).not.toHaveBeenCalled()
  const initial = {
    content: { kind: 'bytes', data: new TextEncoder().encode('<p>preview</p>') },
    resourceAddress: 'dsh-resource://file/session/html/index.html',
    readRelated: vi.fn(), t: makeTranslate(en),
  } as unknown as HtmlBodyProps
  const view = render(<LazyHtmlBody {...initial} />)
  expect(screen.getByRole('status', { name: en.loading })).toBeDefined()
  const current = { ...initial, t: makeTranslate(zh) }
  view.rerender(<LazyHtmlBody {...current} />)
  expect(screen.getByRole('status', { name: zh.loading })).toBeDefined()
  await act(async () => { loading.finish() })
  expect(await screen.findByTestId('loaded-html-body')).toBeDefined()
  expect(loading.requested).toHaveBeenCalledOnce()
  expect(loading.received.mock.lastCall?.[0]).toMatchObject(current)
  expect(screen.queryByRole('status')).toBeNull()
})
