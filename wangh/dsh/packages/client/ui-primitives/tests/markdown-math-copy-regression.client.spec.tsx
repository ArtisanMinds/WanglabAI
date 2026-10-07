// @vitest-environment jsdom
import { cleanup, render } from '@testing-library/react'
import { afterEach, expect, it } from 'vitest'
import { MarkdownText } from './markdown-test-components.tsx'
import { clipboardHtml } from '../src/clipboard-html.ts'
import { latexPreviewMarkdown } from '../src/markdown/latex-preview.ts'
import { MarkdownDelegateProvider } from '../src/markdown/MarkdownDelegate.tsx'

afterEach(cleanup)

it.each([false, true])('renders labeled display equations and preserves their original copy source (streaming: %s)', streaming => {
  const formulas = [
    String.raw`\begin{equation}C_{t} = \frac{I_{\mathrm{bg},t}-I_{\mathrm{ell},t}}{255}, \label{eq:ellipse_darkness}\end{equation}`,
    String.raw`\begin{equation}\mathrm{CV}_{A}(\mathcal{W}) = 100\,\frac{\operatorname{SD}_{t\in\mathcal{W}}(A_t)}{\langle A\rangle_{\mathcal{W}}}, \label{eq:area_cv}\end{equation}`,
  ]
  const source = `$$ ${formulas[0]} $$\n\n$$${formulas[1]} $$`
  const annotationSources = [` ${formulas[0]} `, `${formulas[1]} `]
  const block = (automatic: boolean) => <MarkdownDelegateProvider codePreferences={{ wrap: true, render: automatic, collapse: false, setWrap: () => {} }}>
    <MarkdownText text={source} streaming={streaming} />
  </MarkdownDelegateProvider>
  const view = render(block(false))
  const displays = [...view.container.querySelectorAll('.katex-display')]

  expect(displays).toHaveLength(2)
  expect([...view.container.querySelectorAll('annotation')].map(node => node.textContent)).toEqual(annotationSources)
  expect([...view.container.querySelectorAll('[data-math-source]')].map(node => node.getAttribute('data-math-source')))
    .toEqual([`$$ ${formulas[0]} $$`, `$$${formulas[1]} $$`])
  expect(view.container.querySelector('.katex-error')).toBeNull()
  const copied = new DOMParser().parseFromString(clipboardHtml(view.container), 'text/html')
  expect(copied.querySelectorAll('math')).toHaveLength(2)
  expect([...copied.querySelectorAll('math annotation')].map(node => node.textContent)).toEqual(annotationSources)
  expect(copied.querySelector('.katex-html')).toBeNull()

  view.rerender(block(true))
  expect([...view.container.querySelectorAll('.katex-display')]).toEqual(displays)
})

it.each([false, true])('keeps authored code distinct from delimited mathematics (streaming: %s)', streaming => {
  const source = [
    '从 `A`、`W` 和 `B = -2λWb` 解出 `b`。',
    '',
    '从 $A$、\\(W\\) 和 $B = -2\\lambda Wb$ 解出 $b$。',
    '',
    '$$\\mathbf b=-\\frac12\\mathbf A^{-1}\\mathbf B$$',
    '',
    '`const B = -2 * W * b` 和 `\\(W\\)` 保留原文。',
  ].join('\n')
  const { container } = render(<MarkdownText text={source} streaming={streaming} />)

  expect([...container.querySelectorAll('code')].map(node => node.textContent)).toEqual([
    'A', 'W', 'B = -2λWb', 'b', 'const B = -2 * W * b', '\\(W\\)',
  ])
  expect(container.querySelectorAll('.katex')).toHaveLength(5)
  expect(container.querySelectorAll('.katex-display')).toHaveLength(1)
  expect(container.querySelector('code .katex, .katex code')).toBeNull()
  expect(container.querySelectorAll('.katex-error')).toHaveLength(0)
})

it('preserves LaTeX preview formulas as native MathML in rich clipboard content', () => {
  const markdown = latexPreviewMarkdown(String.raw`\documentclass{article}
\begin{document}
\section{Derivation}
From $B=-2\lambda Wb$ we obtain
\[b=-\frac12 A^{-1}B\]
\end{document}`)
  const { container } = render(<MarkdownText text={markdown} />)
  expect(container.querySelector('h1, h2, h3')?.textContent).toBe('Derivation')
  expect(container.querySelectorAll('.katex')).toHaveLength(2)

  const copied = new DOMParser().parseFromString(clipboardHtml(container), 'text/html')
  expect(copied.querySelectorAll('math')).toHaveLength(2)
  expect(copied.querySelector('math annotation')?.textContent).toContain('B=-2\\lambda Wb')
  expect(copied.querySelector('p[align="center"] math[display="block"]')).not.toBeNull()
  expect(copied.querySelector('math')?.getAttribute('xmlns')).toBe('http://www.w3.org/1998/Math/MathML')
  expect(copied.querySelector('.katex-html')).toBeNull()
})
