import type { Code } from 'mdast'

/** Replace one parser-located code block while retaining surrounding Markdown. */
export function replaceMarkdownCode(text: string, node: Code, code: string): string {
  const start = node.position?.start.offset
  const end = node.position?.end.offset
  if (start === undefined || end === undefined) throw new Error('Code source is unavailable')
  const raw = text.slice(start, end)
  const first = raw.split(/\r?\n/u, 1)[0] ?? ''
  const opening = /^([ \t]*)(`{3,}|~{3,})(.*)$/u.exec(first)
  const preceding = text.slice(text.lastIndexOf('\n', start - 1) + 1, start)
  const continuation = preceding.replace(/(?:[-+*]|\d+[.)])[ \t]+$/u, marker => ' '.repeat(marker.length))
    + (opening?.[1] ?? '')
  const marker = opening?.[2]?.[0] ?? '`'
  const runs = [...code.matchAll(marker === '`' ? /`+/gu : /~+/gu)]
  const length = Math.max(3, opening?.[2]?.length ?? 0, ...runs.map(run => run[0].length + 1))
  const fence = marker.repeat(length)
  const info = opening?.[3] ?? (node.lang ?? '')
  const body = code.split(/\r?\n/u).map(line => `${continuation}${line}`).join('\n')
  return text.slice(0, start) + `${opening?.[1] ?? ''}${fence}${info}\n${body}\n${continuation}${fence}` + text.slice(end)
}
