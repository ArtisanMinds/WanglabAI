/** KaTeX owns the formula DOM; React retains unchanged formulas across stream updates. */

import { memo, useMemo } from 'react'
import type { ReactNode } from 'react'
import clsx from 'clsx'
import katex from 'katex'
import 'katex/contrib/mhchem'
import css from './MarkdownText.module.css'
import type { KatexOptions } from 'katex'

/** KaTeX's parse-only entry, which its typings omit. */
interface ParsingKatex {
  /** Parse TeX source to a syntax tree, throwing KaTeX's `ParseError` for source that does not parse. */
  __parse(tex: string, options: KatexOptions): object
}

/** The KaTeX module including that entry. */
const parsingKatex = katex as typeof katex & ParsingKatex

// Reuse the document-preview/OpenCode cache's bounded, touch-on-read ownership.
// Only generated HTML is shared: every miss still gets its own mutable macros.
const formulaCache = new Map<string, string>()
let cachedCharacters = 0
const MAX_CACHED_FORMULAS = 64
const MAX_CACHED_CHARACTERS = 2_000_000

function equationMacros(): NonNullable<KatexOptions['macros']> {
  return { '\\*': '*', '\\eqref': '\\textup{(#1)}', '\\label': { numArgs: 1, tokens: [] } }
}

function formulaHtml(value: string, displayMode: boolean): string {
  // All other rendering options below are fixed; inline and display output differ.
  const key = `${displayMode ? 'display' : 'inline'}:${value}`
  const cached = formulaCache.get(key)
  if (cached !== undefined) {
    formulaCache.delete(key)
    formulaCache.set(key, cached)
    return cached
  }
  const html = katex.renderToString(value, {
    displayMode,
    throwOnError: true,
    strict: 'ignore',
    trust: false,
    output: 'htmlAndMathml',
    // Equation labels are metadata; KaTeX retains the untouched source in its MathML annotation.
    macros: equationMacros(),
  })
  const characters = key.length + html.length
  if (characters > MAX_CACHED_CHARACTERS) return html
  formulaCache.set(key, html)
  cachedCharacters += characters
  while (formulaCache.size > MAX_CACHED_FORMULAS || cachedCharacters > MAX_CACHED_CHARACTERS) {
    const oldest = formulaCache.entries().next().value!
    formulaCache.delete(oldest[0])
    cachedCharacters -= oldest[0].length + oldest[1].length
  }
  return html
}

/**
 * Whether KaTeX typesets TeX source without a parse error.
 * @param value - The TeX source.
 * @param displayMode - Display (block) versus inline rendering; some commands, such as `\tag`, parse in one only.
 * @returns `false` for source that {@link renderTexToReact} would render as an error.
 */
export function texParses(value: string, displayMode: boolean): boolean {
  try {
    // KaTeX's parse-only entry, which skips building the typeset tree.
    parsingKatex.__parse(value, {
      displayMode, strict: 'ignore',
      // Keep a citation inside the formula source even when KaTeX cannot render it.
      macros: { ...equationMacros(), '\\cite': '\\text{#1}' },
    })
    return true
  } catch {
    return false
  }
}

const MathFormula = memo(function MathFormula({ value, displayMode, source, pending }: {
  value: string
  displayMode: boolean
  source: string
  pending: boolean
}) {
  const html = useMemo(() => {
    if (pending) return null
    try {
      return formulaHtml(value, displayMode)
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
