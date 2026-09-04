import { describe, expect, it } from 'vitest'
import { rankByName } from '@deepseek-ai/dsh-client-ui-primitives'

const named = (...names: string[]) => names.map(name => ({ name }))
const names = (items: readonly { name: string }[]) => items.map(item => item.name)

describe('rankByName', () => {
  it('returns the input list for an empty query', () => {
    const items = named('b', 'a')
    expect(rankByName(items, '')).toBe(items)
  })

  it('ranks prefixes, boundaries, adjacency, gaps, then source order', () => {
    const items = named('q-xylophone', 'qx-long', 'fabulous', 'foo-bar', 'zuv', 'zu1v', 'yu1v', 'zu12v')
    expect(names(rankByName(items, 'QX'))).toEqual(['qx-long', 'q-xylophone'])
    expect(names(rankByName(items, 'fb'))).toEqual(['foo-bar', 'fabulous'])
    expect(names(rankByName(items, 'uv'))).toEqual(['zuv', 'zu1v', 'yu1v', 'zu12v'])
    expect(names(rankByName(items, 'zzz'))).toEqual([])
  })

  it('keeps attached payloads', () => {
    const items = [{ name: 'goal', description: 'g' }, { name: 'plan', description: 'p' }]
    expect(rankByName(items, 'pl')).toEqual([{ name: 'plan', description: 'p' }])
  })
})
