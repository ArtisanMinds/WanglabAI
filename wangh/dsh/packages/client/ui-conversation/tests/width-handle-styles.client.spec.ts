import { readFileSync } from 'node:fs'
import { fileURLToPath } from 'node:url'
import { describe, expect, it } from 'vitest'

const conversationCss = readFileSync(fileURLToPath(new URL(
  '../src/client/skeleton/ConversationRoot.module.css',
  import.meta.url,
)), 'utf8')
const conversationSource = readFileSync(fileURLToPath(new URL(
  '../src/client/skeleton/ConversationRoot.tsx',
  import.meta.url,
)), 'utf8')

/** Return one stylesheet rule body for an exact class selector. */
function rule(css: string, selector: string): string {
  const match = new RegExp(`\\${selector}\\s*\\{([^}]*)\\}`, 's').exec(css)
  expect(match, `missing ${selector} rule`).not.toBeNull()
  return match?.[1] ?? ''
}

describe('conversation preference-controlled width styles', () => {
  it('keeps width drag targets out of the conversation', () => {
    expect(conversationCss).not.toMatch(/\.widthHandle\b/)
    expect(conversationSource).not.toContain('widthHandle')
  })

  it('shares the preference width axis with the composer', () => {
    const body = rule(conversationCss, '.body')
    expect(body).toMatch(/--dsh-chat-content-width:\s*var\(\s*--dsh-chat-user-width,/)
    expect(body).toContain('--dsh-composer-card-max-width: calc(var(--dsh-chat-content-width) + 32px)')
  })

  it('keeps embedded preference widths inside the viewport', () => {
    const body = rule(conversationCss, '.embeddedBody')
    expect(body).toContain('--dsh-chat-content-width: min(calc(100% - 32px), var(--dsh-chat-user-width, 748px))')
    expect(body).toContain('--dsh-composer-card-max-width: min(calc(100% - 16px), calc(var(--dsh-chat-content-width) + 32px))')
  })
})
