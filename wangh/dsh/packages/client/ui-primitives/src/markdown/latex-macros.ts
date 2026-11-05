/** Source-level expansion of document macro definitions for previews. */

interface Definition {
  readonly arity: number
  readonly fallback: string | undefined
  readonly body: string
}

interface ParsedDefinition {
  readonly name: string
  readonly definition: Definition
  /** Source offset after the complete definition. */
  readonly end: number
}

/** Expansion passes; deeper nesting stays unexpanded instead of looping on recursive macros. */
const MAX_EXPANSION_PASSES = 8

const DEFINITION = /\\(?:(?:re)?newcommand|providecommand|DeclareRobustCommand)\*?\s*|\\DeclareMathOperator(\*?)\s*|\\def\s*/y

/**
 * Remove `\newcommand`, `\renewcommand`, `\providecommand`,
 * `\DeclareRobustCommand`, `\DeclareMathOperator`, and parameterless `\def`
 * definitions, then expand their uses, including uses inside math.
 * @param source - Completed LaTeX source.
 * @returns Source without the recognized definitions; malformed definitions stay unchanged.
 */
export function expandLatexDefinitions(source: string): string {
  const definitions = new Map<string, Definition>()
  let output = ''
  let index = 0
  while (index < source.length) {
    const next = source.indexOf('\\', index)
    if (next === -1) {
      output += source.slice(index)
      break
    }
    output += source.slice(index, next)
    const parsed = readDefinition(source, next)
    if (parsed === undefined) {
      output += source.slice(next, next + 2)
      index = next + 2
      continue
    }
    definitions.set(parsed.name, parsed.definition)
    index = parsed.end
  }
  if (definitions.size === 0) return source
  for (let pass = 0; pass < MAX_EXPANSION_PASSES; pass++) {
    const expanded = expandUses(output, definitions)
    if (expanded === output) break
    output = expanded
  }
  return output
}

function readDefinition(source: string, start: number): ParsedDefinition | undefined {
  DEFINITION.lastIndex = start
  const match = DEFINITION.exec(source)
  if (match === null) return undefined
  let position = DEFINITION.lastIndex
  const operator = match[0].startsWith('\\DeclareMathOperator')
  const isDef = match[0].startsWith('\\def')
  let name: string | undefined
  if (source[position] === '{') {
    const group = readGroup(source, position)
    name = group?.content.trim()
    position = group?.end ?? position
  } else {
    name = /^\\(?:[A-Za-z]+|.)/.exec(source.slice(position))?.[0]
    position += name?.length ?? 0
  }
  if (name === undefined || !/^\\(?:[A-Za-z]+|.)$/.test(name)) return undefined
  let arity = 0
  let fallback: string | undefined
  if (!operator && !isDef) {
    position = skipSpaces(source, position)
    const count = /^\[(\d)\]/.exec(source.slice(position))
    if (count !== null) {
      arity = Number(count[1])
      position = skipSpaces(source, position + count[0].length)
      if (source[position] === '[') {
        const close = source.indexOf(']', position)
        if (close === -1) return undefined
        fallback = source.slice(position + 1, close)
        position = close + 1
      }
    }
  }
  position = skipSpaces(source, position)
  if (source[position] !== '{') return undefined
  const body = readGroup(source, position)
  if (body === undefined) return undefined
  const text = operator
    ? `\\operatorname${match[1] === '*' ? '*' : ''}{${body.content}}`
    : body.content
  return { name: name.slice(1), definition: { arity, fallback, body: text }, end: body.end }
}

function expandUses(source: string, definitions: ReadonlyMap<string, Definition>): string {
  const simple = source.replace(/\\([A-Za-z]+)/g, (whole: string, name: string) => {
    const definition = definitions.get(name)
    return definition === undefined || definition.arity !== 0 ? whole : definition.body
  })
  return expandParameterized(simple, definitions)
}

function expandParameterized(source: string, definitions: ReadonlyMap<string, Definition>): string {
  let output = ''
  let index = 0
  const pattern = /\\([A-Za-z]+)/g
  for (let match = pattern.exec(source); match !== null; match = pattern.exec(source)) {
    const definition = definitions.get(match[1] as string)
    if (definition === undefined || definition.arity === 0) continue
    let position = match.index + match[0].length
    const args: string[] = []
    let remaining = definition.arity
    if (definition.fallback !== undefined) {
      const at = skipSpaces(source, position)
      if (source[at] === '[') {
        const close = source.indexOf(']', at)
        if (close === -1) continue
        args.push(source.slice(at + 1, close))
        position = close + 1
      } else args.push(definition.fallback)
      remaining--
    }
    let complete = true
    for (; remaining > 0; remaining--) {
      const at = skipSpaces(source, position)
      const group = source[at] === '{' ? readGroup(source, at) : undefined
      if (group === undefined) {
        complete = false
        break
      }
      args.push(group.content)
      position = group.end
    }
    if (!complete) continue
    output += source.slice(index, match.index)
      + definition.body.replace(/#([1-9])/g, (whole, digit: string) => args[Number(digit) - 1] ?? whole)
    index = position
    pattern.lastIndex = position
  }
  return output + source.slice(index)
}

function readGroup(source: string, start: number): { content: string; end: number } | undefined {
  let depth = 0
  for (let index = start; index < source.length; index++) {
    const character = source[index]
    if (character === '\\') {
      index++
      continue
    }
    if (character === '{') depth++
    else if (character === '}' && --depth === 0) return { content: source.slice(start + 1, index), end: index + 1 }
  }
  return undefined
}

function skipSpaces(source: string, index: number): number {
  while (index < source.length && /\s/.test(source[index] as string)) index++
  return index
}
