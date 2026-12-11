// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { CodeBlock } from '../src/client/markdown/CodeBlock.tsx'
import { MarkdownDelegateProvider } from '../src/client/markdown/MarkdownDelegate.tsx'
import { markdownLabels } from './labels.client.ts'
vi.mock('../src/client/markdown/document-preview.ts', () => ({
  cachedDocumentPreview: () => undefined,
  documentPreview: async (source: string) => source.includes('changed') ? '# Changed document' : '# Original document',
}))
afterEach(cleanup)
const labels = { codeLabel: 'Code', wrapLabel: 'Wrap', unwrapLabel: 'Unwrap' }
const preview = { label: 'Preview', source: 'Source', loading: 'Loading', failed: 'Failed', labels: markdownLabels }
describe('customized code preview and editing', () => {
  it('lets a source-only LaTeX block preview and return to source', async () => {
    render(<CodeBlock code="original latex" lang="latex" copyLabel="Copy" copiedLabel="Copied" toolbarLabels={labels} renderPreview={preview} />)
    fireEvent.click(screen.getByRole('button', { name: 'Preview' }))
    await screen.findByRole('heading', { name: 'Original document' })
    fireEvent.click(screen.getByRole('button', { name: 'Source' }))
    expect(screen.getByText('original latex')).toBeTruthy()
  })
  it('saves with Ctrl+S and previews the saved source before a host refresh', async () => {
    const save = vi.fn(async () => {})
    render(<CodeBlock code="original latex" lang="latex" copyLabel="Copy" copiedLabel="Copied" toolbarLabels={labels} renderPreview={preview}
      editing={{ labels: { edit: 'Edit', save: 'Save', cancel: 'Cancel', saving: 'Saving', failed: 'Failed' }, save }} />)
    fireEvent.click(screen.getByRole('button', { name: 'Edit' }))
    const editor = screen.getByRole('textbox', { name: 'Edit' })
    fireEvent.change(editor, { target: { value: 'changed latex' } })
    fireEvent.keyDown(editor, { key: 's', ctrlKey: true })
    await waitFor(() => expect(save).toHaveBeenCalledWith('changed latex'))
    await waitFor(() => expect(screen.queryByRole('textbox')).toBeNull())
    fireEvent.click(screen.getByRole('button', { name: 'Preview' }))
    await screen.findByRole('heading', { name: 'Changed document' })
  })
  it('uses one local view action and follows changes to the global preview preference', () => {
    const setRender = vi.fn()
    const block = (automatic: boolean) => <MarkdownDelegateProvider codePreferences={{ wrap: true, collapse: false, render: automatic, setWrap: vi.fn(), setRender }}>
      <CodeBlock code="hello" lang="html" copyLabel="Copy" copiedLabel="Copied" toolbarLabels={labels} renderPreview={preview} />
    </MarkdownDelegateProvider>
    const view = render(block(false))
    const toggle = screen.getByRole('button', { name: 'Preview' })
    expect(toggle.textContent).toBe('')
    expect(toggle.querySelector('svg')).not.toBeNull()
    expect(screen.queryByRole('button', { name: 'Auto render' })).toBeNull()
    fireEvent.click(toggle)
    expect(screen.getByTitle('Preview').tagName).toBe('IFRAME')
    expect(setRender).not.toHaveBeenCalled()
    fireEvent.click(screen.getByRole('button', { name: 'Source' }))
    expect(screen.queryByTitle('Preview')).toBeNull()
    view.rerender(block(true))
    expect(screen.getByTitle('Preview').tagName).toBe('IFRAME')
    expect(screen.getAllByRole('button', { name: 'Source' })).toHaveLength(1)
    view.rerender(block(false))
    expect(screen.queryByTitle('Preview')).toBeNull()
    expect(screen.getAllByRole('button', { name: 'Preview' })).toHaveLength(1)
  })
})
