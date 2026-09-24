// @vitest-environment jsdom
import { cleanup, render } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import katex from 'katex'
import { MarkdownText } from '../src/markdown/MarkdownText.tsx'

afterEach(() => {
  cleanup()
  vi.restoreAllMocks()
})

describe('scientific Markdown', () => {
  it('renders escaped optimal-point stars and literal equation references in a Gauss-Newton derivation', () => {
    const source = String.raw`The optimum is $x^\*$ and $J_\*=J(x^\*)$.

$$
\|e_{k+1}\|\le C\|e_k\|^2. \tag{13}
$$

$$
g(x_k)\overset{\eqref{16}}{=}\big(J_\*^\top J_\*+S_\*\big)e_k+O(\|e_k\|^2).
$$`
    const { container } = render(<MarkdownText text={source} />)
    expect(container.querySelectorAll('.katex')).toHaveLength(4)
    expect(container.querySelectorAll('.katex-display')).toHaveLength(2)
    const last = container.querySelectorAll('math')[3]!
    expect(last.querySelector('mover')).not.toBeNull()
    expect(last.textContent).toContain('(16)')
    expect(last.querySelector('annotation')?.textContent).toContain(String.raw`J_\*`)
    expect(last.querySelector('annotation')?.textContent).toContain(String.raw`\eqref{16}`)
  })

  it.each([false, true])('renders chemistry, matrices, aligned equations and Chinese prose, streaming=%s', (streaming) => {
    const source = String.raw`**质量守恒：**反应为 $\ce{2H2 + O2 -> 2H2O}$，温度为 $\pu{298 K}$。

\[
\begin{pmatrix}1 & 2 \\ 3 & 4\end{pmatrix}
\]

\begin{align}
\mathbb{E}[X] &= \mu \\
\operatorname{Var}(X) &= \sigma^2 \tag{1}
\end{align}

| 参数 | 含义 |
| --- | --- |
| $\alpha_i$ | 权重 |
| \(\frac{1}{n}\sum_{i=1}^n x_i\) | 均值 |`
    const { container } = render(<MarkdownText text={source} streaming={streaming} />)
    expect(container.querySelectorAll('.katex')).toHaveLength(6)
    expect(container.querySelectorAll('.katex-display')).toHaveLength(2)
    expect(container.querySelectorAll('table .katex')).toHaveLength(2)
    expect(container.querySelector('strong')?.textContent).toBe('质量守恒：')
    expect(container.querySelector('.katex-error')).toBeNull()
    expect(container.querySelector('.tag')).not.toBeNull()
  })

  it.each([
    String.raw`文字前缀 \[\frac{1}{2}\] 后缀`,
    String.raw`文字前缀 $$\frac{1}{2}$$ 后缀`,
    String.raw`\begin{equation}E = mc^2\end{equation}`,
    String.raw`\begin{gather*}a = b\end{gather*}`,
    String.raw`> \begin{aligned}
> a &= b \\
> c &= d
> \end{aligned}`,
    String.raw`- \begin{equation*}
  E = mc^2
  \end{equation*}`,
  ])('renders display delimiters in their Markdown container: %s', (source) => {
    const { container } = render(<MarkdownText text={source} streaming />)
    expect(container.querySelectorAll('.katex-display')).toHaveLength(1)
    expect(container.querySelector('.katex-error')).toBeNull()
  })

  it.each([
    ['$$', '$$'],
    [String.raw`\[`, String.raw`\]`],
    [String.raw`\begin{equation}`, String.raw`\end{equation}`],
  ])('keeps an unfinished %s block intact across blank lines and stream freezes', (opening, closing) => {
    const head = `First.\n\nSecond.\n\nThird.\n\n${opening}\n`
    const body = String.raw`\begin{aligned}
a &= 1 \\

b &= 2 \\

c &= \frac{3}{4}
\end{aligned}`
    const live = render(<MarkdownText text={head} streaming />)
    const incomplete = `${head}${body}`
    live.rerender(<MarkdownText text={incomplete} streaming />)
    expect(live.container.querySelector('.katex')).toBeNull()
    expect(live.container.textContent).toContain(body)
    const complete = `${incomplete}\n${closing}\n\nAfter.\n\nMore.\n\nLast.`
    live.rerender(<MarkdownText text={complete} streaming />)
    const fresh = render(<MarkdownText text={complete} streaming />)
    expect(live.container.innerHTML).toBe(fresh.container.innerHTML)
    expect(live.container.querySelectorAll('.katex-display')).toHaveLength(1)
    expect(live.container.textContent).toContain('After.')
  })

  it('retains a completed formula without typesetting it on every appended word', () => {
    const typeset = vi.spyOn(katex, 'renderToString')
    const source = 'Value $E = mc^2$.'
    const live = render(<MarkdownText text={source} streaming />)
    const formula = live.container.querySelector('.katex')
    for (let index = 1; index <= 8; index += 1) {
      live.rerender(<MarkdownText text={`${source}${' more'.repeat(index)}`} streaming />)
    }
    expect(typeset).toHaveBeenCalledTimes(1)
    expect(live.container.querySelector('.katex')).toBe(formula)
    live.rerender(<MarkdownText text={`${source} changed $x^2$.`} streaming />)
    expect(typeset).toHaveBeenCalledTimes(2)
    expect(live.container.querySelector('.katex')).toBe(formula)
  })

  it.each(['```', '~~~~'])('renders a closed %s math fence before the reply finishes', (fence) => {
    const source = `${fence}math\n\\frac{1}{2}`
    const live = render(<MarkdownText text={source} streaming />)
    expect(live.container.querySelector('.katex')).toBeNull()
    const complete = `${source}\n${fence}`
    live.rerender(<MarkdownText text={complete} streaming />)
    expect(live.container.querySelectorAll('.katex-display')).toHaveLength(1)
    const formula = live.container.querySelector('.katex')
    live.rerender(<MarkdownText text={`${complete}\n\nMore explanation.\n\nNext.\n\nLast.`} streaming />)
    expect(live.container.querySelector('.katex')).toBe(formula)
    expect(live.container.querySelector('annotation')?.textContent).toContain(String.raw`\frac{1}{2}`)
    expect(live.container.querySelector('pre')).toBeNull()
  })

  it('handles math fences inside lists without consuming later code blocks', () => {
    const source = '- Formula\n\n  ```math\n  x^2\n  ```\n\n```ts\nconst x = 1\n```'
    const live = render(<MarkdownText text={source} streaming />)
    expect(live.container.querySelector('li .katex-display')).not.toBeNull()
    expect(live.container.querySelector('pre code')?.textContent).toContain('const x = 1')
  })

  it('preserves native MathML and SVG namespaces for assistive readers and roots', () => {
    const { container } = render(<MarkdownText text={String.raw`$\sqrt{\frac{a}{b}}$`} />)
    expect(container.querySelector('math')?.namespaceURI).toBe('http://www.w3.org/1998/Math/MathML')
    expect(container.querySelector('svg')?.namespaceURI).toBe('http://www.w3.org/2000/svg')
    expect(container.querySelector('annotation')?.textContent).toBe(String.raw`\sqrt{\frac{a}{b}}`)
  })

  it('retains malformed source and keeps untrusted markup inert', () => {
    const malformed = String.raw`$\frac{<img src=x onerror=alert(1)>$`
    const source = `${malformed}\n\n${String.raw`$\href{javascript:alert(1)}{unsafe}$`}`
    const { container } = render(<MarkdownText text={source} streaming />)
    expect(container.querySelector('img, script, a, [onerror]')).toBeNull()
    expect(container.textContent).toContain(malformed)
    expect(container.querySelector('.katex-error')).toBeNull()
  })

  it('keeps TeX examples and escaped delimiters literal', () => {
    const source = [
      '`\\ce{H2O}`',
      '```tex',
      String.raw`\begin{equation}x = 1\end{equation}`,
      String.raw`\[x = 1\]`,
      '```',
      String.raw`\\[escaped\\]`,
    ].join('\n\n')
    const { container } = render(<MarkdownText text={source} />)
    expect(container.querySelector('.katex')).toBeNull()
    expect(container.querySelector('pre code')?.textContent).toContain(String.raw`\begin{equation}`)
  })
})
