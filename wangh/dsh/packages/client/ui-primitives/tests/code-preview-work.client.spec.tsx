// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { CodeBlock } from '../src/client/markdown/CodeBlock.tsx'
import { MarkdownDelegateProvider } from '../src/client/markdown/MarkdownDelegate.tsx'
import { documentPreview } from '../src/client/markdown/document-preview.ts'
import { highlightToHtml } from '../src/client/markdown/highlight.ts'
import { useViewportHighlighting } from '../src/client/markdown/useViewportHighlighting.ts'
import { markdownLabels } from './labels.client.ts'

vi.mock('../src/client/markdown/useViewportHighlighting.ts', () => ({ useViewportHighlighting: vi.fn(() => true) }))
vi.mock('../src/client/markdown/document-preview.ts', () => ({
  cachedDocumentPreview: () => undefined,
  documentPreview: vi.fn(async () => '# Document preview'),
}))
vi.mock('../src/client/markdown/highlight.ts', async importOriginal => ({
  ...await importOriginal<typeof import('../src/client/markdown/highlight.ts')>(),
  highlightToHtml: vi.fn(() => undefined),
}))

const toolbarLabels = { codeLabel: 'Code', wrapLabel: 'Wrap', unwrapLabel: 'Unwrap' }
const renderPreview = { label: 'Preview', source: 'Source', loading: 'Loading', failed: 'Failed',
  expand: 'Expand', collapse: 'Collapse', labels: markdownLabels }
const code = String.raw`\section{Document preview}`

function block(automatic = true, collapsed = false) {
  return <MarkdownDelegateProvider codePreferences={{ render: automatic, collapse: collapsed, wrap: false, setWrap: vi.fn(), setRender: vi.fn() }}>
    <CodeBlock code={code} lang="latex" {...markdownLabels.code} toolbarLabels={toolbarLabels} renderPreview={renderPreview} />
  </MarkdownDelegateProvider>
}

beforeEach(() => {
  vi.clearAllMocks()
  vi.mocked(useViewportHighlighting).mockReturnValue(true)
})
afterEach(cleanup)

it('waits for viewport activation before starting an automatic document preview', async () => {
  vi.mocked(useViewportHighlighting).mockReturnValue(false)
  const view = render(block())
  expect(documentPreview).not.toHaveBeenCalled()
  expect(highlightToHtml).not.toHaveBeenCalled()
  expect(view.container.querySelector('pre')?.textContent).toBe(code)

  vi.mocked(useViewportHighlighting).mockReturnValue(true)
  view.rerender(block())
  await screen.findByRole('heading', { name: 'Document preview' })
  expect(documentPreview).toHaveBeenCalledTimes(1)
  expect(highlightToHtml).not.toHaveBeenCalled()
})

it('runs only the selected source or preview renderer and keeps copying source', async () => {
  const writeText = vi.fn(async () => {})
  const clipboard = Object.getOwnPropertyDescriptor(navigator, 'clipboard')
  Object.defineProperty(navigator, 'clipboard', { configurable: true, value: { writeText } })
  try {
    const view = render(block())
    await screen.findByRole('heading', { name: 'Document preview' })
    expect(highlightToHtml).not.toHaveBeenCalled()
    fireEvent.click(screen.getByRole('button', { name: markdownLabels.code.copyLabel }))
    await waitFor(() => expect(writeText).toHaveBeenCalledWith(code))
    fireEvent.click(screen.getByRole('button', { name: 'Source' }))
    expect(screen.queryByRole('heading')).toBeNull()
    expect(view.container.querySelector('pre')?.textContent).toBe(code)
    expect(highlightToHtml).toHaveBeenCalledTimes(1)
    fireEvent.click(screen.getByRole('button', { name: 'Preview' }))
    await screen.findByRole('heading', { name: 'Document preview' })
    expect(highlightToHtml).toHaveBeenCalledTimes(1)
  } finally {
    if (clipboard !== undefined) Object.defineProperty(navigator, 'clipboard', clipboard)
    else Reflect.deleteProperty(navigator, 'clipboard')
  }
})

it('defers collapsed previews and cancels their active conversion on collapse', async () => {
  render(block(true, true))
  expect(documentPreview).not.toHaveBeenCalled()
  expect(highlightToHtml).not.toHaveBeenCalled()
  fireEvent.click(screen.getByRole('button', { name: 'Expand' }))
  await screen.findByRole('heading', { name: 'Document preview' })
  const signal = vi.mocked(documentPreview).mock.calls[0]![1]
  expect(signal.aborted).toBe(false)
  fireEvent.click(screen.getByRole('button', { name: 'Collapse' }))
  expect(signal.aborted).toBe(true)
  expect(screen.queryByRole('heading')).toBeNull()
  expect(highlightToHtml).not.toHaveBeenCalled()
})

it('does not start document conversion with automatic previews disabled', () => {
  render(block(false))
  expect(documentPreview).not.toHaveBeenCalled()
  expect(highlightToHtml).toHaveBeenCalledTimes(1)
  expect(screen.getByRole('button', { name: 'Preview' })).toBeTruthy()
})
