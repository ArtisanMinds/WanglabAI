// @vitest-environment jsdom
import { cleanup, render, screen } from '@testing-library/react'
import { afterEach, expect, it, vi } from 'vitest'
import { CodePreview } from '../src/markdown/CodePreview.tsx'
import { latexPreviewMarkdown } from '../src/markdown/latex-preview.ts'
import { markdownLabels } from './labels.client.ts'

afterEach(cleanup)

it.each([false, true])('previews a formatted LaTeX title and inline quantities without splitting prose (document: %s)', async fullDocument => {
  const title = String.raw`\title{\LARGE\textbf{磁性微机器人集群}}`
  const body = String.raw`\maketitle
\begin{abstract}
流速为 \(7.5\text{--}12.5\,\mathrm{mL/min}\) 时，在 \(80\,\mathrm{mT}\) 下增加。
\end{abstract}
\section{结果}
\[E = mc^2\]`
  const code = fullDocument
    ? String.raw`\documentclass{article}${title}\begin{document}${body}\end{document}`
    : title + body
  const failure = vi.fn()
  const { container } = render(<CodePreview code={code} language="latex" label="Preview"
    loadingLabel="Loading" wrap labels={markdownLabels} onFailure={failure} />)

  await screen.findByRole('heading', { level: 1, name: '磁性微机器人集群' })
  const paragraph = [...container.querySelectorAll('p')].find(node => node.textContent?.startsWith('流速为'))
  expect(paragraph?.querySelectorAll('.katex')).toHaveLength(2)
  expect(paragraph?.textContent).toContain('下增加。')
  expect(container.querySelectorAll('.katex-display')).toHaveLength(1)
  expect(container.querySelector('.katex-error')).toBeNull()
  expect(container.textContent).not.toContain('html-tag')
  expect(container.textContent).not.toContain('html-attr')
  expect(failure).not.toHaveBeenCalled()
})

it('preserves equations and formats repeated previews without leaking title state', () => {
  expect(latexPreviewMarkdown(String.raw`\title{\textbf{First}}\maketitle Text $x^2$ inline. \[a=b\]`)).toBe(
    '# First\n\nText $x^{2}$ inline.\n\n$$\na=b\n$$\n',
  )
  expect(latexPreviewMarkdown(String.raw`\title{Second}\maketitle\begin{align}a&=b\\c&=d\end{align}`)).toBe(
    '# Second\n\n$$\n\\begin{align}a&=b\\\\c&=d\\end{align}\n$$\n',
  )
})
