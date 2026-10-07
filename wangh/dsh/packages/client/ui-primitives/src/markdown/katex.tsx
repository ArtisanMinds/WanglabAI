/** KaTeX owns the formula DOM; React retains unchanged formulas across stream updates. */

import { memo, useMemo } from 'react'
import type { ReactNode } from 'react'
import clsx from 'clsx'
import katex from 'katex'
import 'katex/contrib/mhchem'
import css from './MarkdownText.module.css'

const MathFormula = memo(function MathFormula({ value, displayMode, source, pending }: {
  value: string
  displayMode: boolean
  source: string
  pending: boolean
}) {
  const html = useMemo(() => {
    if (pending) return null
    try {
      return katex.renderToString(value, {
        displayMode,
        throwOnError: true,
        strict: 'ignore',
        trust: false,
        output: 'htmlAndMathml',
        // Equation labels are metadata; KaTeX retains the untouched source in its MathML annotation.
        macros: { '\\*': '*', '\\eqref': '\\textup{(#1)}', '\\label': { numArgs: 1, tokens: [] } },
      })
    } catch {
      // Incomplete or unsupported TeX stays readable without a mid-stream error flash.
      return null
    }
  }, [value, displayMode, pending])

  const className = clsx(displayMode && css.mathBlock, html === null && css.mathSource)
  if (html === null) return <span className={className} data-math-source={source}>{source}</span>

  // Only KaTeX-generated, untrusted-mode markup enters here. Native parsing
  // preserves MathML/SVG namespaces and avoids a second React tree per glyph.
  return <span className={className || undefined} data-math-source={source} dangerouslySetInnerHTML={{ __html: html }} />
})

/**
 * Render TeX with chemistry support and no trusted commands.
 * @param value - Formula source without Markdown delimiters.
 * @param displayMode - Whether the formula occupies its own line.
 * @param source - Original source retained when parsing fails or a fence is incomplete.
 * @param pending - Whether the parser is still waiting for a closing display fence.
 * @returns A memoized formula with native MathML, or readable source.
 */
export function renderTexToReact(
  value: string,
  displayMode: boolean,
  source = value,
  pending = false,
): ReactNode {
  return <MathFormula value={value} displayMode={displayMode} source={source} pending={pending} />
}
