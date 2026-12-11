// @vitest-environment jsdom
import { cleanup, fireEvent, render } from '@testing-library/react'
import { afterEach, expect, it } from 'vitest'
import katex from 'katex'
import { readFileSync } from 'node:fs'
import { dirname, resolve } from 'node:path'
import { fileURLToPath } from 'node:url'
import { MarkdownText } from './markdown-test-components.tsx'
import { clipboardHtml } from '../src/client/clipboard-html.ts'
import { copyMarkdownSelection } from '../src/client/markdown/copy-selection.ts'
import { latexPreviewMarkdown } from '../src/client/markdown/latex-preview.ts'
import { parseGfmWithMath } from '../src/client/markdown/parse.ts'
import { MarkdownDelegateProvider } from '../src/client/markdown/MarkdownDelegate.tsx'
import css from '../src/client/markdown/MarkdownText.module.css'

const formulaStyles = readFileSync(resolve(dirname(fileURLToPath(import.meta.url)), '../src/client/markdown/MarkdownText.module.css'), 'utf8')
  .replace(/:global\(([^)]+)\)/g, '$1')
  .replace(/\.(markdown|mathBlock|mathSource|compact)\b/g, (_, name: string) => `.${css[name]}`)

afterEach(() => {
  document.getSelection()?.removeAllRanges()
  cleanup()
})

const magneticFieldCases = String.raw`$$\begin{cases}
\bm B(\bm r,\vartheta)
=\frac{\mu_0}{4\pi r^3}
\left(3\hat{\bm r}\hat{\bm r}^{\top}-\bm I\right)\bm\mu_m(\vartheta)\\
\bm\mu_m(\vartheta)
=\mu_m[\cos\vartheta,\sin\vartheta,0]^{\top}
\end{cases}$$`
const magneticFieldSource = `${magneticFieldCases}\n\n` + String.raw`其中 $\bm r$ 为矢量，$r=\|\bm r\|$，$\mu_0$ 与 $f$ 为参数。

$$\bm F_p=(\bm\mu_p\cdot\nabla)\bm B$$`

it.each([false, true])('renders multiline dollar cases without swallowing following inline formulas (streaming: %s)', streaming => {
  const root = parseGfmWithMath(magneticFieldSource)
  expect(root.children[0]).toMatchObject({
    type: 'math',
    value: magneticFieldCases.slice(2, -2),
    data: { mathPending: false, mathSource: magneticFieldCases },
  })
  const { container } = render(<MarkdownText text={magneticFieldSource} streaming={streaming} />)
  expect(container.querySelectorAll('.katex')).toHaveLength(6)
  expect(container.querySelectorAll('.katex-display')).toHaveLength(2)
  expect(container.querySelector('annotation')?.textContent).toBe(magneticFieldCases.slice(2, -2))
  expect(container.querySelectorAll('.katex-error')).toHaveLength(0)
  const sources = [...container.querySelectorAll('[data-math-source]')].map(node => node.getAttribute('data-math-source'))
  expect(sources).toEqual([
    magneticFieldCases, String.raw`$\bm r$`, String.raw`$r=\|\bm r\|$`, String.raw`$\mu_0$`, '$f$',
    String.raw`$$\bm F_p=(\bm\mu_p\cdot\nabla)\bm B$$`,
  ])
  const copied = new DOMParser().parseFromString(clipboardHtml(container), 'text/html')
  expect(copied.querySelectorAll('math')).toHaveLength(6)
  expect(copied.querySelector('math annotation')?.textContent).toBe(magneticFieldCases.slice(2, -2))
  expect(copied.querySelector('.katex-html')).toBeNull()
})

it('preserves pending multiline dollar source until its closing pair arrives', () => {
  const partial = magneticFieldCases.slice(0, -2)
  const view = render(<MarkdownText text={partial} streaming />)
  expect(view.container.querySelector('.katex')).toBeNull()
  expect(view.container.querySelector('[data-math-source]')?.getAttribute('data-math-source')).toBe(partial)
  expect(view.container.textContent).toBe(partial)
  expect(new DOMParser().parseFromString(clipboardHtml(view.container), 'text/html').body.textContent).toBe(partial)

  view.rerender(<MarkdownText text={magneticFieldSource} streaming />)
  expect(view.container.querySelectorAll('.katex')).toHaveLength(6)
  expect(view.container.querySelectorAll(`.${css.mathSource}`)).toHaveLength(0)
  const formula = view.container.querySelector('.katex-display')
  view.rerender(<MarkdownText text={magneticFieldSource} />)
  expect(view.container.querySelector('.katex-display')).toBe(formula)
  expect(view.container.querySelector('[data-math-source]')?.getAttribute('data-math-source')).toBe(magneticFieldCases)
})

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
      expect(getComputedStyle(block.querySelector('.katex-tag')!).marginInlineStart).not.toBe('2em')
    }
    for (const [index, label] of [[2, '(1)'], [3, '(A)'], [4, '(B)']] as const) {
      const tag = blocks[index]!.querySelector('.katex-tag')!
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

it.each(['MarkdownText', 'file preview'])('copies a partial %s formula selection with its complete equation and right-aligned Word number', (renderer) => {
  const source = String.raw`$$a=b\tag{3}$$`
  const { container } = render(renderer === 'MarkdownText'
    ? <MarkdownText text={source} />
    : <div onCopy={event => copyMarkdownSelection(event.nativeEvent, event.currentTarget)}
      dangerouslySetInnerHTML={{ __html: katex.renderToString(String.raw`a=b\tag{3}`, { displayMode: true }) }} />)
  const display = container.querySelector('.katex-display')!
  const selection = document.getSelection()!
  selection.removeAllRanges()
  const range = document.createRange()
  range.selectNodeContents(display.querySelector('.katex-html .katex-base')!)
  selection.addRange(range)

  const data = new Map<string, string>()
  fireEvent.copy(display, {
    clipboardData: { setData: (type: string, value: string) => data.set(type, value) },
  })

  expect(data.get('text/markdown')).toContain('a=b')
  expect(data.get('text/plain')).toBe(data.get('text/markdown'))
  expect(data.get('text/markdown')).toContain('\\tag{3}')
  expect(data.get('text/markdown')).toMatch(/^\$\$/)
  const copied = new DOMParser().parseFromString(data.get('text/html')!, 'text/html')
  const table = copied.querySelector('table[role="presentation"]')!
  expect(table).not.toBeNull()
  expect(table.getAttribute('width')).toBe('100%')
  const cells = table.querySelectorAll('td')
  expect(cells[0]!.style.width).toBe(cells[2]!.style.width)
  expect(cells[1]!.hasAttribute('width')).toBe(false)
  expect(table.querySelector('td[align="right"]')?.textContent).toBe('(3)')
  expect(table.querySelector<HTMLTableCellElement>('td[align="right"]')?.style.textAlign).toBe('right')
  expect(table.querySelector('math[display="block"]')).not.toBeNull()
})

it('keeps consecutive multidigit equation numbers intact and with their formulas in Word HTML', () => {
  const formulas = [
    String.raw`\Delta T = a + T_p - b.\tag{17}`,
    String.raw`q_{\mathrm{new}}(t)=\begin{cases}q_0(t), & t<a,\\q_p(t-a), & a\le t\le a+T_p,\\q_0(t-\Delta T), & a+T_p<t\le T_0+\Delta T.\end{cases}\tag{18}`,
    String.raw`x=y\tag{123}`,
  ]
  const labels = ['(17)', '(18)', '(123)']
  const { container } = render(<MarkdownText text={formulas.map(value => `$$${value}$$`).join('\n\n组合后的执行轨迹为：\n\n')} />)
  const copied = new DOMParser().parseFromString(clipboardHtml(container), 'text/html')
  const tables = copied.querySelectorAll<HTMLTableElement>('table[role="presentation"]')
  expect(tables).toHaveLength(3)
  for (const [index, table] of [...tables].entries()) {
    const row = table.rows[0]!
    const [left, equation, tag] = [...row.cells]
    expect(table.style.pageBreakInside).toBe('avoid')
    expect(table.getAttribute('style')).toContain('mso-table-layout-alt:fixed')
    expect(row.style.pageBreakInside).toBe('avoid')
    expect(row.getAttribute('style')).toContain('page-break-inside:avoid')
    expect(left!.getAttribute('width')).toBe(tag!.getAttribute('width'))
    expect(Number(tag!.getAttribute('width'))).toBeGreaterThanOrEqual(64)
    expect(left!.style.width).toBe(tag!.style.width)
    expect(equation!.getAttribute('align')).toBe('center')
    expect(equation!.querySelector('math annotation')?.textContent).toBe(formulas[index])
    expect(equation!.querySelector('math mtable[width="100%"]')).toBeNull()
    expect(tag!.textContent).toBe(labels[index])
    expect(tag!.hasAttribute('nowrap')).toBe(true)
    expect(tag!.getAttribute('style')).toContain('mso-no-wrap:yes')
    expect(tag!.style.whiteSpace).toBe('nowrap')
    expect(tag!.querySelector('p')?.style.whiteSpace).toBe('nowrap')
    expect(tag!.querySelector('p')?.getAttribute('align')).toBe('right')
    const visibleMath = equation!.querySelector('math')!.cloneNode(true) as Element
    visibleMath.querySelectorAll('annotation').forEach(node => node.remove())
    expect(visibleMath.textContent).not.toContain(labels[index])
  }
  expect(Number(tables[2]!.rows[0]!.cells[2]!.getAttribute('width')))
    .toBeGreaterThan(Number(tables[0]!.rows[0]!.cells[2]!.getAttribute('width')))
  expect(tables[1]!.querySelectorAll('math mtable')).toHaveLength(1)
})
