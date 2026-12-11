/** Numbered citations, cross-references, captions, and footnotes for LaTeX previews. */
import type { parse } from '@unified-latex/unified-latex-util-parse'

type LatexNode = ReturnType<typeof parse>['content'][number]
type LatexMacro = Extract<LatexNode, { type: 'macro' }>
type LatexArgument = NonNullable<LatexMacro['args']>[number]

const CITATIONS = new Set([
  'cite', 'citep', 'citet', 'citealp', 'citealt', 'citeauthor', 'citeyear', 'parencite', 'textcite',
  'autocite', 'footcite', 'supercite', 'Cite', 'Citep', 'Citet',
])
const REFERENCES = new Set(['ref', 'autoref', 'cref', 'Cref', 'nameref', 'pageref', 'vref'])
const SECTIONS = ['section', 'subsection', 'subsubsection'] as const
const FLOATS: Readonly<Record<string, 'figure' | 'table'>> = {
  'figure': 'figure', 'figure*': 'figure', 'wrapfigure': 'figure', 'subfigure': 'figure',
  'table': 'table', 'table*': 'table', 'wraptable': 'table',
}
const EQUATIONS = new Set(['equation', 'align', 'gather', 'multline', 'eqnarray', 'flalign', 'alignat'])
const TABULARS = new Set(['tabular', 'tabular*', 'tabularx', 'longtable', 'array'])
const RULES = new Set(['hline', 'toprule', 'midrule', 'bottomrule', 'cline', 'cmidrule', 'specialrule'])
const BIBLIOGRAPHY_MACROS = new Set(['bibliography', 'printbibliography'])
const REMOVED_MACROS = new Set(['label', 'bibliographystyle', 'addbibresource', 'nocite'])
const UNRESOLVED = '??'

interface Numbering {
  readonly labels: Map<string, string>
  readonly citations: Map<string, number>
  /** Whether `thebibliography` fixed the citation numbers before first use. */
  bibliography: boolean
}

interface Counters {
  readonly sections: number[]
  figure: number
  table: number
  equation: number
}

interface Names {
  readonly figure: string
  readonly table: string
  readonly colon: string
  readonly open: string
  readonly close: string
}

/**
 * Number citations in first-use order (or `thebibliography` order), resolve
 * `\ref`-style references to section, float, and equation numbers, prefix
 * float captions, and render footnotes inline. Unknown labels render as `??`.
 * @param nodes - Document body in source order; it is not mutated.
 * @param cjk - Whether captions use Chinese float names.
 * @returns Body nodes the generic converter can print without leaking keys.
 */
export function resolveLatexReferences(nodes: readonly LatexNode[], cjk: boolean): LatexNode[] {
  const numbering: Numbering = { labels: new Map(), citations: new Map(), bibliography: false }
  collectBibliography(nodes, numbering)
  number(nodes, numbering, { sections: [0, 0, 0], figure: 0, table: 0, equation: 0 }, undefined)
  const names: Names = cjk
    ? { figure: '图', table: '表', colon: '：', open: '（', close: '）' }
    : { figure: 'Figure', table: 'Table', colon: ': ', open: ' (', close: ')' }
  // The second pass meets floats and equations in the numbering pass's order.
  return transform(nodes, numbering, names, { sections: [0, 0, 0], figure: 0, table: 0, equation: 0 }, undefined)
}

function collectBibliography(nodes: readonly LatexNode[], numbering: Numbering): void {
  visit(nodes, (node) => {
    if (node.type !== 'environment' || envName(node) !== 'thebibliography') return
    visit(node.content, (item) => {
      if (item.type !== 'macro' || item.content !== 'bibitem') return
      const key = requiredText(item)
      if (key !== undefined && !numbering.citations.has(key)) numbering.citations.set(key, numbering.citations.size + 1)
    })
  })
  numbering.bibliography = numbering.citations.size > 0
}

function number(
  nodes: readonly LatexNode[],
  numbering: Numbering,
  counters: Counters,
  target: string | undefined,
): void {
  let current = target
  for (const [index, node] of nodes.entries()) {
    if (node.type === 'macro') {
      const level = SECTIONS.indexOf(node.content as typeof SECTIONS[number])
      if (level !== -1 && !starred(node)) {
        counters.sections[level] = (counters.sections[level] ?? 0) + 1
        for (let deeper = level + 1; deeper < SECTIONS.length; deeper++) counters.sections[deeper] = 0
        current = counters.sections.slice(0, level + 1).join('.')
      } else if (node.content === 'label') {
        const key = requiredText(node)
        if (key !== undefined && current !== undefined) numbering.labels.set(key, current)
      } else if (CITATIONS.has(node.content)) {
        for (const key of citationKeys(node, nodes, index).keys) {
          if (!numbering.bibliography && !numbering.citations.has(key)) numbering.citations.set(key, numbering.citations.size + 1)
        }
      }
      for (const arg of node.args ?? []) number(arg.content, numbering, counters, current)
      continue
    }
    if (node.type === 'environment' || node.type === 'mathenv') {
      const env = envName(node)
      const float = FLOATS[env]
      let scope = current
      if (float !== undefined) scope = String(++counters[float])
      else if (EQUATIONS.has(env)) scope = String(++counters.equation)
      number(node.content, numbering, counters, scope)
      continue
    }
    if ('content' in node && Array.isArray(node.content)) number(node.content, numbering, counters, current)
  }
}

function transform(
  nodes: readonly LatexNode[],
  numbering: Numbering,
  names: Names,
  counters: Counters,
  float: { readonly kind: 'figure' | 'table'; readonly number: number } | undefined,
): LatexNode[] {
  const nested = (content: readonly LatexNode[], scope = float): LatexNode[] =>
    transform(content, numbering, names, counters, scope)
  const output: LatexNode[] = []
  for (let index = 0; index < nodes.length; index++) {
    const node = nodes[index] as LatexNode
    if (node.type === 'macro') {
      if (REMOVED_MACROS.has(node.content)) continue
      if (CITATIONS.has(node.content)) {
        const cited = citationKeys(node, nodes, index)
        index += cited.consumed
        const numbers = cited.keys.map(key => String(numbering.citations.get(key) ?? UNRESOLVED))
        output.push(text(`[${[...numbers, ...cited.notes].join(', ')}]`))
        continue
      }
      if (REFERENCES.has(node.content) || node.content === 'eqref') {
        const key = requiredText(node)
        const value = key === undefined ? UNRESOLVED : numbering.labels.get(key) ?? UNRESOLVED
        output.push(text(node.content === 'eqref' ? `(${value})` : value))
        continue
      }
      if (node.content === 'caption' && float !== undefined) {
        const caption = requiredArgument(node)?.content ?? []
        output.push({ type: 'parbreak' }, text(`${names[float.kind]} ${float.number}${names.colon}`),
          ...nested(caption, undefined), { type: 'parbreak' })
        continue
      }
      if (node.content === 'footnote') {
        const note = requiredArgument(node)?.content ?? []
        output.push(text(names.open), ...nested(note, undefined), text(names.close))
        continue
      }
      if (node.content === 'bibitem') {
        const key = requiredText(node)
        // The parser attaches the item text as a trailing unmarked argument.
        const entry = node.args?.findLast(arg => arg.openMark === '' && arg.content.length > 0)?.content ?? []
        output.push({ type: 'parbreak' }, text(`[${key === undefined ? UNRESOLVED : numbering.citations.get(key) ?? UNRESOLVED}] `),
          ...nested(entry))
        continue
      }
      if (BIBLIOGRAPHY_MACROS.has(node.content)) {
        if (!numbering.bibliography) {
          for (const [key, value] of numbering.citations) output.push({ type: 'parbreak' }, text(`[${value}] ${key}`))
        }
        continue
      }
      output.push(node.args === undefined ? node : {
        ...node,
        args: node.args.map(arg => ({ ...arg, content: nested(arg.content) })),
      })
      continue
    }
    if (node.type === 'environment' || node.type === 'mathenv') {
      const env = envName(node)
      if (env === 'thebibliography') {
        output.push(...nested(node.content))
        continue
      }
      const kind = FLOATS[env]
      if (kind !== undefined) {
        const scope = { kind, number: ++counters[kind] }
        output.push({ ...node, content: nested(node.content, scope) })
        continue
      }
      if (TABULARS.has(env)) {
        // Rules have no Markdown table form and would otherwise become empty rows.
        output.push({ ...node, content: nested(node.content.filter(item => item.type !== 'macro' || !RULES.has(item.content))) })
        continue
      }
      if (!EQUATIONS.has(env)) {
        output.push({ ...node, content: nested(node.content) })
        continue
      }
      const equation = ++counters.equation
      const content = nested(node.content)
      // KaTeX numbers only explicit tags; a single equation keeps its LaTeX number.
      output.push({ ...node, content: env === 'equation' ? [...content, tag(equation)] : content })
      continue
    }
    if ('content' in node && Array.isArray(node.content)) {
      output.push({ ...node, content: nested(node.content) } as LatexNode)
      continue
    }
    output.push(node)
  }
  return output
}

function tag(value: number): LatexNode {
  return {
    type: 'macro',
    content: 'tag',
    args: [{ type: 'argument', openMark: '{', closeMark: '}', content: [text(String(value))] }],
  }
}

interface CitationKeys {
  readonly keys: string[]
  readonly notes: string[]
  /** Following siblings that carried the arguments of a macro unknown to the parser. */
  readonly consumed: number
}

function citationKeys(node: LatexMacro, siblings: readonly LatexNode[], index: number): CitationKeys {
  if (node.args !== undefined) {
    const required = requiredArgument(node)
    const notes = node.args.filter(arg => arg.openMark === '[' && arg.content.length > 0).map(arg => plain(arg.content))
    return { keys: splitKeys(required === undefined ? '' : plain(required.content)), notes, consumed: 0 }
  }
  // Package macros unknown to the parser leave `[note]{keys}` as following siblings.
  let cursor = index + 1
  const notes: string[] = []
  while (siblings[cursor]?.type === 'string' && (siblings[cursor] as { content: string }).content === '[') {
    const close = siblings.findIndex((item, at) => at > cursor && item.type === 'string' && item.content === ']')
    if (close === -1) break
    const note = plain(siblings.slice(cursor + 1, close))
    if (note !== '') notes.push(note)
    cursor = close + 1
  }
  const group = siblings[cursor]
  if (group?.type !== 'group') return { keys: [], notes: [], consumed: 0 }
  return { keys: splitKeys(plain(group.content)), notes, consumed: cursor - index }
}

function splitKeys(value: string): string[] {
  return value.split(',').map(key => key.trim()).filter(key => key !== '')
}

function requiredArgument(node: LatexMacro): LatexArgument | undefined {
  return node.args?.findLast(arg => arg.openMark === '{')
}

function requiredText(node: LatexMacro): string | undefined {
  const argument = requiredArgument(node)
  const value = argument === undefined ? '' : plain(argument.content).trim()
  return value === '' ? undefined : value
}

function plain(nodes: readonly LatexNode[]): string {
  return nodes.map((node) => {
    if (node.type === 'string') return node.content === '~' ? ' ' : node.content
    if (node.type === 'whitespace') return ' '
    if ('content' in node && Array.isArray(node.content)) return plain(node.content)
    return ''
  }).join('')
}

function starred(node: LatexMacro): boolean {
  return node.args?.[0]?.content.some(item => item.type === 'string' && item.content === '*') === true
}

function envName(node: Extract<LatexNode, { type: 'environment' | 'mathenv' }>): string {
  const env: unknown = node.env
  if (typeof env === 'string') return env
  return typeof env === 'object' && env !== null && 'content' in env && typeof env.content === 'string' ? env.content : ''
}

function text(content: string): LatexNode {
  return { type: 'string', content }
}

function visit(nodes: readonly LatexNode[], callback: (node: LatexNode) => void): void {
  for (const node of nodes) {
    callback(node)
    if (node.type === 'macro') for (const arg of node.args ?? []) visit(arg.content, callback)
    else if ('content' in node && Array.isArray(node.content)) visit(node.content, callback)
  }
}
