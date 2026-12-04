import { describe, expect, it, vi } from 'vitest'
import { CommandConflicts } from '../src/client/command-conflicts.ts'
import { REWIND } from '../src/client/command-names.ts'

describe('main-view command catalog lifecycle', () => {
  it('invalidates the old catalog when the main view is released without reading it again', async () => {
    let complete!: (names: readonly string[]) => void
    const read = vi.fn(() => new Promise<readonly string[]>(resolve => { complete = resolve }))
    const conflicts = new CommandConflicts(read)
    const pending = conflicts.check('old-session')
    await conflicts.check(undefined)
    complete([REWIND])
    await pending
    expect(read.mock.calls).toEqual([['old-session']])
    expect(conflicts.allows(REWIND)).toBe(true)
  })

  it('keeps the new session catalog when a previous read completes after rebinding', async () => {
    let complete!: (names: readonly string[]) => void
    const conflicts = new CommandConflicts(id => id === 'old-session'
      ? new Promise<readonly string[]>(resolve => { complete = resolve })
      : Promise.resolve([]))
    const pending = conflicts.check('old-session')
    await conflicts.check(undefined)
    await conflicts.check('new-session')
    complete([REWIND])
    await pending
    expect(conflicts.allows(REWIND)).toBe(true)
  })
})
