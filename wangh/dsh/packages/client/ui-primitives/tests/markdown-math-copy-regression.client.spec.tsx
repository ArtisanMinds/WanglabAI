// @vitest-environment jsdom
import { cleanup, render } from '@testing-library/react'
import { afterEach, expect, it } from 'vitest'
import { readFileSync } from 'node:fs'
import { dirname, resolve } from 'node:path'
import { fileURLToPath } from 'node:url'
import { MarkdownText } from './markdown-test-components.tsx'
import { clipboardHtml } from '../src/clipboard-html.ts'
import { latexPreviewMarkdown } from '../src/markdown/latex-preview.ts'
import { MarkdownDelegateProvider } from '../src/markdown/MarkdownDelegate.tsx'
import css from '../src/markdown/MarkdownText.module.css'

const formulaStyles = readFileSync(resolve(dirname(fileURLToPath(import.meta.url)), '../src/markdown/MarkdownText.module.css'), 'utf8')
  .replace(/:global\(([^)]+)\)/g, '$1')
  .replace(/\.(markdown|mathBlock|mathSource|compact)\b/g, (_, name: string) => `.${css[name]}`)

afterEach(cleanup)

it.each([false, true])('suppresses only generated equation numbers and retains authored tags and copy source (streaming: %s)', (streaming) => {
  const formulas = [
    String.raw`\begin{equation}a=b\label{eq:first}\end{equation}`,
    String.raw`\begin{equation}c=d\label{eq:second}\end{equation}`,
    String.raw`\begin{equation}e=f\tag{1}\label{eq:authored}\end{equation}`,
    String.raw`g=h\tag{A}`,
    String.raw`\begin{align}i&=j\\k&=l\tag{B}\end{align}`,
  ]
  const style = document.createElement('style')
  style.textContent = formulaStyles
  document.head.appendChild(style)
  try {
    const { container } = render(<MarkdownText text={formulas.map(value => `$$\n${value}\n$$`).join('\n\n')} streaming={streaming} />)
    const blocks = [...container.querySelectorAll('.katex-display')]
    expect(blocks).toHaveLength(formulas.length)
    expect(blocks.every(block => block.parentElement?.classList.contains(css.mathBlock!))).toBe(true)
    expect([...container.querySelectorAll('annotation')].map(node => node.textContent)).toEqual(formulas)
    expect([...container.querySelectorAll('[data-math-source]')].map(node => node.getAttribute('data-math-source')))
      .toEqual(formulas.map(value => `$$\n${value}\n$$`))
    for (const block of blocks.slice(0, 2)) {
      const automatic = block.querySelector('.eqn-num')!
      expect(automatic).not.toBeNull()
      expect(getComputedStyle(automatic).display).toBe('none')
      expect(getComputedStyle(block.querySelector('.tag')!).marginInlineStart).not.toBe('2em')
    }
    for (const [index, label] of [[2, '(1)'], [3, '(A)'], [4, '(B)']] as const) {
      const tag = blocks[index]!.querySelector('.tag')!
      expect(tag.textContent).toContain(label)
      expect(getComputedStyle(tag).display).not.toBe('none')
      expect(getComputedStyle(tag).marginInlineStart).toBe('2em')
    }
    const copied = new DOMParser().parseFromString(clipboardHtml(container), 'text/html')
    expect([...copied.querySelectorAll('math annotation')].map(node => node.textContent)).toEqual(formulas)
    expect(copied.querySelector('.katex-html')).toBeNull()
    expect(copied.querySelector('math')?.getAttribute('xmlns')).toBe('http://www.w3.org/1998/Math/MathML')
  } finally {
    style.remove()
  }
})

it.each([false, true])('renders labeled display equations and preserves their original copy source (streaming: %s)', (streaming) => {
  const formulas = [
    String.raw`\begin{equation}C_{t} = \frac{I_{\mathrm{bg},t}-I_{\mathrm{ell},t}}{255}, \label{eq:ellipse_darkness}\end{equation}`,
    String.raw`\begin{equation}\mathrm{CV}_{A}(\mathcal{W}) = 100\,\frac{\operatorname{SD}_{t\in\mathcal{W}}(A_t)}{\langle A\rangle_{\mathcal{W}}}, \label{eq:area_cv}\end{equation}`,
  ]
  const source = `$$ ${formulas[0]} $$\n\n$$${formulas[1]} $$`
  const annotationSources = [` ${formulas[0]} `, `${formulas[1]} `]
  const block = (automatic: boolean) => <MarkdownDelegateProvider
    codePreferences={{ wrap: true, render: automatic, collapse: false, setWrap: () => {} }}>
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

it.each([false, true])('keeps authored code distinct from delimited mathematics (streaming: %s)', (streaming) => {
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

it('retains unsupported citations as readable TeX rather than stripping the authored reference', () => {
  const source = String.raw`$$\begin{equation}a=b\label{eq:original}\cite{method}\end{equation}$$`
  const { container } = render(<MarkdownText text={source} />)
  expect(container.querySelector('[data-math-source]')?.getAttribute('data-math-source')).toBe(source)
  expect(container.textContent).toBe(source)
  const copied = new DOMParser().parseFromString(clipboardHtml(container), 'text/html')
  expect(copied.body.textContent).toBe(source)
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
