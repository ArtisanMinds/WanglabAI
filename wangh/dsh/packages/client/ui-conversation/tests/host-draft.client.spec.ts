// @vitest-environment jsdom
import { describe, expect, it, vi } from 'vitest'
import type { Context } from '@deepseek-ai/cordis'
import { SessionInputShell } from '../src/client/input/facade.ts'
import { hostDraftInsertion, hostImageFile, hostPassageReference, appendedDraftContext } from '../src/client/input/host-draft.ts'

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
    expect(hostDraftInsertion({ ...data, text: ' ' })).toBeUndefined()
  })
  it('accepts one PNG capture as an attachable image, with or without text', () => {
    const image = { name: 'page-3.png', dataUrl: 'data:image/png;base64,iVBORw0KGgo=' }
    const data = { type: 'wangh:dsh:insert-draft', sessionId: 'paper-chat', requestId: 'b', text: '', image }
    expect(hostDraftInsertion(data)).toEqual(data)
    expect(hostDraftInsertion({ ...data, image: { ...image, dataUrl: 'data:text/html;base64,PGI+' } })).toBeUndefined()
    expect(hostDraftInsertion({ ...data, image: { ...image, name: '' } })).toBeUndefined()
    const file = hostImageFile(image)
    expect(file.name).toBe('page-3.png')
    expect(file.type).toBe('image/png')
    expect(file.size).toBe(8)
  })
  it('accepts one writing source as a plain-text draft attachment', () => {
    const file = new File(['\\section{Methods}'], 'main.tex', { type: 'text/plain' })
    const data = { type: 'wangh:dsh:insert-draft', sessionId: 'writing-chat', requestId: 'a', text: '', file }
    expect(hostDraftInsertion(data)).toEqual(data)
    expect(hostDraftInsertion({ ...data, text: 'conflicting text' })).toBeUndefined()
    expect(hostDraftInsertion({ ...data, file: new File(['x'], 'main.tex') })).toBeUndefined()
    expect(hostDraftInsertion({ ...data, file: new File([new Uint8Array(2 * 1024 * 1024 + 1)], 'main.tex', { type: 'text/plain' }) })).toBeUndefined()
  })
  it('rejects a Library passage with an invalid source or conflicting text', () => {
    const passage = { paperId: 'paper-1', filename: 'paper.pdf', page: 5, endPage: 5, label: 'Selected text · p. 5',
      text: 'The selected evidence.', translated: false }
    const data = { type: 'wangh:dsh:insert-draft', sessionId: 'paper-chat', requestId: 'passage', text: '', passage }
    expect(hostDraftInsertion(data)).toEqual(data)
    expect(hostDraftInsertion({ ...data, passage: { ...passage, paperId: 'other/path' } })).toBeUndefined()
    expect(hostDraftInsertion({ ...data, passage: { ...passage, endPage: 4 } })).toBeUndefined()
    expect(hostDraftInsertion({ ...data, text: passage.text })).toBeUndefined()
  })
  it('cites the exact region once and allows a captionless crop', () => {
    const passage = { paperId: 'paper-a', page: 5, endPage: 5, filename: 'Paper.pdf', label: 'Figure 1 · p. 5',
      text: '', translated: false, regionId: 'page-5/fig-1', documentId: 'doc-a' }
    const data = { type: 'wangh:dsh:insert-draft', sessionId: 'chat', requestId: 'crop', text: '', passage }
    expect(hostDraftInsertion(data)).toBeUndefined()
    expect(hostDraftInsertion({ ...data, image: { name: 'crop.png', dataUrl: 'data:image/png;base64,iVBORw0KGgo=' } })).toBeDefined()
    const chip = hostPassageReference(passage)
    expect(chip.clipboardText).toBe('@Figure 1 · p. 5')
    expect(chip.ref).toContain('/library/papers/paper-a?page=5&region=page-5%2Ffig-1&document=doc-a')
    expect(chip.ref.match(/\/library\/papers/g)).toHaveLength(1)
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
