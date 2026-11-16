// @vitest-environment jsdom
import { describe, expect, it, vi } from 'vitest'
import type { Context } from '@deepseek-ai/cordis'
import { SessionInputShell } from '../src/client/input/facade.ts'
import { hostDraftInsertion, appendedDraftContext } from '../src/client/input/host-draft.ts'

describe('host draft context', () => {
  it('keeps user text before the inserted paper context', () => {
    expect('My question' + appendedDraftContext('My question', 'Paper A, page 4'))
      .toBe('My question\n\nPaper A, page 4\n\n')
    expect(appendedDraftContext('', 'Paper A')).toBe('Paper A\n\n')
  })
  it('only accepts bounded draft insertions with an explicit session', () => {
    const data = { type: 'wangh:dsh:insert-draft', sessionId: 'paper-chat', requestId: 'a', text: 'Paper A' }
    expect(hostDraftInsertion(data)).toEqual(data)
    expect(hostDraftInsertion({ ...data, type: 'session.prompt' })).toBeUndefined()
    expect(hostDraftInsertion({ ...data, text: 'x'.repeat(32_001) })).toBeUndefined()
    expect(hostDraftInsertion({ ...data, sessionId: null })).toBeUndefined()
  })
  it('appends a paper quote in the real composer without sending or replacing the existing draft', () => {
    const sink = vi.fn()
    const shell = new SessionInputShell({ actx: {} as Context, defaultSink: sink,
      commandAttachments: { serialize: async () => [], release: () => {}, unsupportedNotice: token => token } })
    try {
      shell.setDraft('My existing question')
      const { draft, draftRev } = shell.snapshot
      expect(shell.insertText(appendedDraftContext(draft, 'Paper A, page 4\nEvidence'), {
        start: draft.length, end: draft.length, draftRev,
      })).toBe(true)
      expect(shell.snapshot.draft).toBe('My existing question\n\nPaper A, page 4\nEvidence\n\n')
      expect(sink).not.toHaveBeenCalled()
    } finally { shell.dispose() }
  })
})
