// @vitest-environment jsdom
import { cleanup, render, screen } from '@testing-library/react'
import { afterEach, expect, it, vi } from 'vitest'
import { CodePreview } from '../src/client/markdown/CodePreview.tsx'
import { latexPreviewMarkdown } from '../src/client/markdown/latex-preview.ts'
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

it('numbers citations, references, captions, and tables instead of leaking keys', () => {
  const markdown = latexPreviewMarkdown(String.raw`\section{Intro}\label{sec:intro}
Robot position~\cite{mahoney2014generating} and \citep[p.~3]{a,b}; see Sec.~\ref{sec:intro}, Fig.~\ref{fig:arm},
Eq.~\eqref{eq:energy} and \ref{missing}.\footnote{Note}
\begin{equation}E=mc^2\label{eq:energy}\end{equation}
\begin{figure}\includegraphics{arm.png}\caption{Arm}\label{fig:arm}\end{figure}
\begin{table}\caption{Results}\begin{tabular}{|c|c|}\hline a & b \\ \hline c & d \\ \hline\end{tabular}\end{table}
\bibliography{refs}`)
  expect(markdown).toMatch(/Robot position\s\\\[1\] and \\\[2, 3, p\.\s3\]; see Sec\.\s1, Fig\.\s1,\sEq\.\s\(1\) and \?\?\. \(Note\)/)
  expect(markdown).toContain(String.raw`\begin{equation}E=mc^{2}\tag{1}\end{equation}`)
  expect(markdown).toContain('Figure 1: Arm')
  expect(markdown).toContain('Table 1: Results\n\n| a | b |\n| - | - |\n| c | d |')
  expect(markdown).toContain('\\[1] mahoney2014generating')
  expect(markdown).not.toMatch(/sec:intro|fig:arm|eq:energy/)
})

it('expands document macros and keeps thebibliography numbering and entries', () => {
  expect(latexPreviewMarkdown(String.raw`\newcommand{\R}{\mathbb{R}}\newcommand{\norm}[2][2]{\lVert #2\rVert_{#1}}
\DeclareMathOperator*{\argmin}{arg\,min}
引用\cite{k2}，$x\in\R$，$\norm{v}$，$\norm[1]{w}$，$\argmin f$。
\begin{thebibliography}{9}\bibitem{k1} A. One.\bibitem{k2} B. Two.\end{thebibliography}`)).toBe(
    String.raw`引用\[2]，$x\in\mathbb{R}$，$\lVert v\rVert_{2}$，$\lVert w\rVert_{1}$，$\operatorname*{arg\,min}f$。` + '\n\n\\[1] A. One.\n\n\\[2] B. Two.\n',
  )
})

it.each([
  ['malformed and parameterized definitions', String.raw`\newcommand{\bad}[2]{x}\def\D{d}\renewcommand\E{e}\newcommand{x}{y}\newcommand{\open}{z
$\D\E$ \bad{1} \providecommand{\twice}[1][o]{#1#1}\twice \twice[k] \newcommand{\nobody}`],
  ['references without targets', String.raw`\nocite{x}\citep{} \citet \ref{} \label{orphan} \cite[]{} \bibitem{}\bibliographystyle{plain}\caption{Loose}\begin{itemize}\item a\end{itemize}`],
  ['unnumbered and nested structure', String.raw`\section*{S}\subsection{A}\subsubsection{B}\label{b}\ref{b} \begin{figure*}\begin{subfigure}{x}\caption{Inner}\end{subfigure}\caption{Outer}\end{figure*}\begin{tabular}{c}\hline\end{tabular}{\bf group}`],
])('previews %s without leaking raw keys', (_name, source) => {
  const markdown = latexPreviewMarkdown(source)
  expect(markdown.trim()).not.toBe('')
  expect(markdown).not.toContain('orphan')
})
