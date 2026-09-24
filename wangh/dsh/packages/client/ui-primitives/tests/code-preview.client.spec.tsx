// @vitest-environment jsdom
import { afterEach, describe, expect, it, vi } from 'vitest'
import { cleanup, fireEvent, render, waitFor } from '@testing-library/react'
import { CodeBlock } from '../src/markdown/CodeBlock.tsx'

afterEach(() => { cleanup(); vi.restoreAllMocks() })

describe('document code previews', () => {
  it('renders LaTeX prose and formulas through the shared Markdown renderer while copying the source', async () => {
    const source = String.raw`\subsection{Topology-Guided Navigation}

The flow rate is $10\,\mathrm{mL/min}$ and \(x^2\).

\[x = \frac{a}{b}\]`
    const writeText = vi.fn().mockResolvedValue(undefined)
    Object.defineProperty(navigator, 'clipboard', { configurable: true, value: { writeText } })
    const view = render(<CodeBlock code={`${source}\n`} lang="latex" />)
    expect(view.queryByRole('heading')).toBeNull()
    fireEvent.click(view.getByRole('button', { name: '预览' }))
    expect(await view.findByRole('heading', { name: 'Topology-Guided Navigation' })).toBeTruthy()
    expect(view.container.querySelectorAll('[data-code-preview] .katex').length).toBe(3)
    fireEvent.click(view.getByRole('button', { name: '复制' }))
    await waitFor(() => { expect(writeText).toHaveBeenCalledWith(source) })
    fireEvent.click(view.getByRole('button', { name: '源码' }))
    expect(view.container.querySelector('[data-code-preview]')).toBeNull()
    expect(view.container.querySelector('pre')?.textContent).toBe(source)
  })

  it('applies the preference only after streaming finishes and follows preference changes', async () => {
    const view = render(<CodeBlock code="# Preview title" lang="markdown" preview streaming />)
    expect(view.queryByRole('heading')).toBeNull()
    view.rerender(<CodeBlock code="# Preview title" lang="markdown" preview />)
    expect(await view.findByRole('heading', { name: 'Preview title' })).toBeTruthy()
    view.rerender(<CodeBlock code="# Preview title" lang="markdown" preview={false} />)
    expect(view.queryByRole('heading')).toBeNull()
  })

  it('keeps malformed LaTeX available as source', async () => {
    const source = String.raw`\section{unfinished`
    const view = render(<CodeBlock code={source} lang="tex" preview />)
    expect(await view.findByText('无法预览，已显示源码')).toBeTruthy()
    expect(view.container.querySelector('pre')?.parentElement?.hidden).toBe(false)
    expect(view.container.querySelector('pre')?.textContent).toBe(source)
  })

  it('isolates HTML without script, same-origin or remote-resource access', () => {
    const code = '<h1>Example</h1><script>parent.document.body.innerHTML="bad"</script>'
    const view = render(<CodeBlock code={code} lang="html" preview />)
    const frame = view.getByTitle('预览')
    expect(frame.getAttribute('sandbox')).toBe('')
    expect(frame.getAttribute('srcdoc')).toContain("default-src 'none'")
    expect(view.container.querySelector('pre')?.textContent).toBe(code)
  })

  it('keeps programming code and oversized documents as source', () => {
    const view = render(<CodeBlock code="const x = 1" lang="js" preview />)
    expect(view.queryByRole('button', { name: '预览' })).toBeNull()
    view.rerender(<CodeBlock code={'# Title\n'.repeat(20_000)} lang="markdown" preview />)
    expect(view.queryByRole('heading')).toBeNull()
  })
})
