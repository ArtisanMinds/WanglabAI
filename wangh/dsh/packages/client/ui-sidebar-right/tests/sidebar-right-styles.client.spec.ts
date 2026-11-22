/** Right sidebar slide style contracts. */
import { readFileSync } from 'node:fs'
import { fileURLToPath } from 'node:url'
import { describe, expect, it } from 'vitest'

const css = readFileSync(fileURLToPath(new URL('../src/client/shell/SidebarRight.module.css', import.meta.url)), 'utf8')
  .replace(/\/\*[\s\S]*?\*\//g, ' ')

/** Each innermost rule in source order: its selector list and normalized declarations. */
const rules = [...css.matchAll(/([^{}]+)\{([^{}]*)\}/g)].map(([, selectorList = '', body = '']) => ({
  selectors: selectorList.replace(/^[\s\S]*@media[^{]*$/, '').split(',').map(value => value.trim()),
  declarations: new Map(body.split(';').filter(part => part.includes(':')).map((part) => {
    const colon = part.indexOf(':')
    return [part.slice(0, colon).trim(), part.slice(colon + 1).trim().replace(/\s+/g, ' ')] as const
  })),
}))

describe('SidebarRight.module.css', () => {
  const items = [":global([data-dockkit-host='dock'])", ':global([data-dockkit-empty])', ':global([data-dockkit-divider])', '.returnBar']

  it('removes the open and close slides for reduced motion', () => {
    const reduce = css.slice(css.indexOf('@media (prefers-reduced-motion: reduce)'))
    const selectors = [...items.map(item => `.panel ${item}`), ...items.map(item => `.panel[data-sidebar-right-open] ${item}`)]
    const motion = rules.find(rule => rule.selectors.join() === selectors.join())
    expect(motion).toBeDefined()
    expect(reduce).toContain(selectors[selectors.length - 1])
    expect(motion?.declarations.get('transition')).toBe('none')
  })
})
