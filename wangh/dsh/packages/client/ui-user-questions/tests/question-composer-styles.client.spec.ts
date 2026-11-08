import { readFileSync } from 'node:fs'
import { fileURLToPath } from 'node:url'
import { describe, expect, it } from 'vitest'

const stylesheet = readFileSync(
  fileURLToPath(new URL('../src/client/QuestionComposer.module.css', import.meta.url)),
  'utf8',
).replace(/\/\*[\s\S]*?\*\//g, ' ')

function declarations(selector: string): string[] {
  const escaped = selector.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')
  const rule = new RegExp(`(?:^|\\})\\s*${escaped}\\s*\\{([^{}]*)\\}`).exec(stylesheet)
  if (rule === null) throw new Error(`QuestionComposer.module.css has no \`${selector}\` rule`)
  return (rule[1] ?? '').split(';').map(part => part.trim()).filter(Boolean)
}

describe('QuestionComposer long questions', () => {
  it('caps the question at three lines and scrolls it inside the header', () => {
    expect(declarations('.title')).toEqual(expect.arrayContaining([
      'max-height: calc(3lh + 2px)',
      'overflow-y: auto',
      'overflow-wrap: anywhere',
    ]))
  })

  it('keeps the option list as the card scrollport below a fixed header', () => {
    expect(declarations('.header')).toContain('flex-shrink: 0')
    expect(declarations('.body')).toEqual(expect.arrayContaining(['min-height: 0', 'overflow-y: auto']))
  })
})
