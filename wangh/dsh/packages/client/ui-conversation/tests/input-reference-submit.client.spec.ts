/**
 * Reference-submit transaction coverage: chips serialize through their
 * owner, stay resident through Host rejection, and clear only after an
 * accepted prompt.
 */
import { describe, expect, it, vi } from 'vitest'
import type { ClientContext } from '@deepseek-ai/dsh-client-runtime/client'
import type { InputTriggerController, SubmitOutcome } from '@deepseek-ai/dsh-client-ui-input-trigger/client'
import { SessionInputShell } from '../src/client/input/facade.ts'
import type { DraftAttachmentId } from '../src/client/input/contract.ts'
import type { DraftFileAttachment } from '../src/client/contract/attachments.ts'

const mention = '@[Research](dsh-session:InNvdXJjZSI)'
const spacedMention = '@[Research notes](dsh-session:InNvdXJjZSI)'
const commandImages = {
  serialize: () => Promise.resolve([]),
  release: () => {},
  unsupportedNotice: (token: string) => `${token.trim()} images-unsupported`,
}
const attachmentDeps = {
  commandImages,
  filesUnsupportedNotice: (token: string) => `${token.trim()} files-unsupported`,
}

function chip(shell: SessionInputShell): void {
  shell.setDraft('@res')
  const accepted = shell.insertReference({
    source: 'reference',
    ref: mention,
    label: 'Research',
    clipboardText: mention,
  }, {
    start: 0,
    end: 4,
    draftRev: shell.snapshot.draftRev,
  })
  expect(accepted).toBe(true)
}

describe('reference submission', () => {
  it('promotes staged attachments only on submit and keeps the draft on promotion failure', async () => {
    const staged: DraftFileAttachment = {
      path: 'attachment:upload-a/report.pdf', attachmentId: 'upload-a',
      reference: { source: 'reference', ref: '@report.pdf', label: 'report.pdf', clipboardText: '@report.pdf' },
    }
    const committed = { path: '/workspace/report (1).pdf', reference: {
      ...staged.reference, ref: '@"/workspace/report (1).pdf"',
    } }
    const prepareFiles = vi.fn().mockRejectedValueOnce(new Error('Workspace unavailable')).mockResolvedValueOnce([committed])
    const sink = vi.fn(() => Promise.resolve<SubmitOutcome>({ kind: 'success' }))
    const shell = new SessionInputShell({
      actx: {} as ClientContext, defaultSink: sink, prepareFiles,
      inputTriggers: () => ({ serializeReference: (_source: string, ref: string) => Promise.resolve(ref), track: vi.fn() }) as unknown as InputTriggerController,
      ...attachmentDeps,
    })
    shell.setDraft('Read this file')
    shell.addFiles([staged])
    expect(prepareFiles).not.toHaveBeenCalled()
    shell.submit()
    await vi.waitFor(() => { expect(shell.snapshot.phase).toBe('plain') })
    expect(sink).not.toHaveBeenCalled()
    expect(shell.snapshot.files).toEqual([staged])
    expect(shell.snapshot.draft).toBe('Read this file')
    shell.submit()
    await vi.waitFor(() => { expect(shell.snapshot.files).toEqual([]) })
    expect(sink).toHaveBeenCalledWith('@"/workspace/report (1).pdf"\nRead this file', [], 'queue', expect.any(AbortSignal))
  })

  it('serializes uploaded files with the reference owner while keeping editable text and persistence separate', async () => {
    const path = '/workspace/research notes.pdf'
    const file: DraftFileAttachment = { path, reference: {
      source: 'reference', ref: `@"${path}"`, label: 'research notes.pdf', appearance: 'file', clipboardText: `@"${path}"`,
    } }
    const serializeReference = vi.fn((_source: string, ref: string) => Promise.resolve(ref))
    const sink = vi.fn<() => Promise<SubmitOutcome>>()
      .mockResolvedValueOnce({ kind: 'error', text: 'Host rejected this prompt' })
      .mockResolvedValueOnce({ kind: 'success' })
    const shell = new SessionInputShell({
      actx: {} as ClientContext,
      inputTriggers: () => ({ serializeReference, track: vi.fn() }) as unknown as InputTriggerController,
      defaultSink: sink,
      ...attachmentDeps,
    })
    const mirrorText = vi.fn()
    const mirrorFiles = vi.fn()
    shell.bindMirror(mirrorText, mirrorFiles)
    shell.setDraft('Summarize this paper')
    shell.addFiles([file, file])
    expect(shell.snapshot.draft).toBe('Summarize this paper')
    expect(shell.snapshot.files).toEqual([file])
    expect(mirrorText).toHaveBeenLastCalledWith('Summarize this paper')
    expect(mirrorFiles).toHaveBeenLastCalledWith([file])
    shell.submit('steer')
    expect(shell.addFiles([{ ...file, path: '/workspace/late.pdf' }])).toBe(false)
    shell.removeFile(path)
    expect(shell.snapshot.files).toEqual([file])
    await vi.waitFor(() => { expect(shell.snapshot.phase).toBe('plain') })
    expect(sink).toHaveBeenLastCalledWith(`${file.reference.ref}\nSummarize this paper`, [], 'steer', expect.any(AbortSignal))
    expect(serializeReference).toHaveBeenLastCalledWith('reference', file.reference.ref, expect.any(AbortSignal))
    expect(shell.snapshot.files).toEqual([file])
    expect(shell.snapshot.draft).toBe('Summarize this paper')
    shell.submit()
    await vi.waitFor(() => { expect(shell.snapshot.files).toEqual([]) })
    expect(mirrorFiles).toHaveBeenLastCalledWith([])
    expect(shell.snapshot.draft).toBe('')
  })

  it('admits a file-only draft once and lets detached files remain outside the prompt', async () => {
    const files: DraftFileAttachment[] = ['keep.txt', 'remove.txt'].map(name => ({
      path: `/workspace/${name}`,
      reference: { source: 'reference', ref: `@/workspace/${name}`, label: name, clipboardText: `@/workspace/${name}` },
    }))
    const pending = Promise.withResolvers<SubmitOutcome>()
    const sink = vi.fn(() => pending.promise)
    const shell = new SessionInputShell({
      actx: {} as ClientContext,
      defaultSink: sink,
      inputTriggers: () => ({
        serializeReference: (_source: string, ref: string) => Promise.resolve(ref), track: vi.fn(),
      }) as unknown as InputTriggerController,
      ...attachmentDeps,
    })
    shell.addFiles(files)
    shell.removeFile('/workspace/remove.txt')
    shell.removeFile('/workspace/already-removed.txt')
    shell.submit()
    shell.submit()
    await vi.waitFor(() => { expect(sink).toHaveBeenCalledTimes(1) })
    expect(sink).toHaveBeenCalledWith('@/workspace/keep.txt', [], 'queue', expect.any(AbortSignal))
    pending.resolve({ kind: 'success' })
    await vi.waitFor(() => { expect(shell.snapshot.files).toEqual([]) })
    expect(shell.snapshot.draft).toBe('')
  })

  it('retains uploaded references when serialization fails and never submits after disposal', async () => {
    const file: DraftFileAttachment = {
      path: '/workspace/report.pdf',
      reference: { source: 'reference', ref: '@/workspace/report.pdf', label: 'report.pdf', clipboardText: '@/workspace/report.pdf' },
    }
    const pending = Promise.withResolvers<string>()
    let signal: AbortSignal | undefined
    const serializeReference = vi.fn((_source: string, _ref: string, received: AbortSignal) => {
      signal = received
      return pending.promise
    })
    const sink = vi.fn()
    const shell = new SessionInputShell({
      actx: {} as ClientContext, defaultSink: sink,
      inputTriggers: () => ({ serializeReference, track: vi.fn() }) as unknown as InputTriggerController,
      ...attachmentDeps,
    })
    shell.addFiles([file])
    shell.submit()
    shell.dispose()
    expect(signal?.aborted).toBe(true)
    pending.resolve(file.reference.ref)
    await pending.promise
    await Promise.resolve()
    expect(sink).not.toHaveBeenCalled()
    expect(shell.snapshot.files).toEqual([file])
    expect(shell.addFiles([file])).toBe(false)

    const unavailable = new SessionInputShell({ actx: {} as ClientContext, defaultSink: sink, ...attachmentDeps })
    unavailable.addFiles([file])
    unavailable.submit()
    await vi.waitFor(() => { expect(unavailable.snapshot.phase).toBe('plain') })
    expect(unavailable.snapshot.files).toEqual([file])
    expect(unavailable.notices.getSnapshot()?.text).toContain('no serializer for reference source "reference"')
    expect(sink).not.toHaveBeenCalled()
  })

  it('refuses commands that cannot consume file attachments without losing either input', async () => {
    const command = vi.fn(() => Promise.resolve<SubmitOutcome>({ kind: 'success' }))
    const claim = { token: '/compact ', submit: command }
    const shell = new SessionInputShell({
      actx: {} as ClientContext, defaultSink: vi.fn(),
      inputTriggers: () => ({ adjudicate: () => Promise.resolve({ claim }), track: vi.fn() }) as unknown as InputTriggerController,
      ...attachmentDeps,
    })
    shell.addFiles([{
      path: '/workspace/report.pdf',
      reference: { source: 'reference', ref: '@/workspace/report.pdf', label: 'report.pdf', clipboardText: '@/workspace/report.pdf' },
    }])
    shell.setDraft('/compact ')
    shell.submit()
    await vi.waitFor(() => { expect(shell.snapshot.phase).toBe('claimed') })
    expect(command).not.toHaveBeenCalled()
    expect(shell.snapshot.files).toHaveLength(1)
    expect(shell.notices.getSnapshot()?.text).toBe('/compact files-unsupported')
    shell.submit()
    expect(command).not.toHaveBeenCalled()
    expect(shell.snapshot.files).toHaveLength(1)
  })

  it('mirrors canonical reference text so a persisted draft remains resolvable after remount', async () => {
    const mirror = vi.fn()
    const first = new SessionInputShell({
      actx: {} as ClientContext,
      defaultSink: vi.fn(),
      ...attachmentDeps,
    })
    first.bindMirror(mirror)
    first.setDraft('@res')
    expect(first.insertReference({
      source: 'reference',
      ref: spacedMention,
      label: 'Research notes',
      appearance: 'session',
      clipboardText: spacedMention,
    }, {
      start: 0,
      end: 4,
      draftRev: first.snapshot.draftRev,
    })).toBe(true)
    expect(first.snapshot.draft).toBe('@Research notes ')
    expect(mirror).toHaveBeenLastCalledWith(`${spacedMention} `)

    const sink = vi.fn(() => Promise.resolve<SubmitOutcome>({ kind: 'success' }))
    const restored = new SessionInputShell({
      actx: {} as ClientContext,
      defaultSink: sink,
      ...attachmentDeps,
    })
    restored.setDraft(mirror.mock.calls.at(-1)?.[0] as string)
    restored.submit()
    await vi.waitFor(() => {
      expect(sink).toHaveBeenCalledWith(spacedMention, [], 'queue', expect.any(AbortSignal))
    })
  })

  it('retains the chip on Host failure and clears it only after a later accepted retry', async () => {
    const serializeReference = vi.fn(() => Promise.resolve(mention))
    const sink = vi.fn<(
      _text: string,
      _imageIds: readonly DraftAttachmentId[],
      _mode: 'queue' | 'steer',
      _signal: AbortSignal,
    ) => Promise<SubmitOutcome>>()
      .mockResolvedValueOnce({ kind: 'error', text: 'snapshot unavailable' })
      .mockResolvedValueOnce({ kind: 'success' })
    const inputTriggers = {
      serializeReference,
      track: vi.fn(),
    } as unknown as InputTriggerController
    const shell = new SessionInputShell({
      actx: {} as ClientContext,
      inputTriggers: () => inputTriggers,
      defaultSink: sink,
      ...attachmentDeps,
    })
    chip(shell)
    expect(shell.snapshot).toMatchObject({
      draft: '@Research ',
      occurrences: [{ source: 'reference', ref: mention, label: 'Research', offset: 0, length: 9 }],
    })

    shell.submit('queue')
    expect(shell.snapshot.phase).toBe('submitting')
    await vi.waitFor(() => {
      expect(shell.snapshot.phase).toBe('plain')
    })
    expect(sink).toHaveBeenNthCalledWith(1, mention, [], 'queue', expect.any(AbortSignal))
    expect(shell.snapshot).toMatchObject({
      draft: '@Research ',
      occurrences: [{ source: 'reference', ref: mention, label: 'Research', offset: 0, length: 9 }],
    })
    expect(shell.notices.getSnapshot()).toMatchObject({
      level: 'error',
      text: 'snapshot unavailable',
    })

    shell.submit('queue')
    await vi.waitFor(() => {
      expect(shell.snapshot.draft).toBe('')
    })
    expect(sink).toHaveBeenNthCalledWith(2, mention, [], 'queue', expect.any(AbortSignal))
    expect(shell.snapshot.occurrences).toEqual([])
    expect(serializeReference).toHaveBeenCalledTimes(2)
  })

  it('blocks submission and retains the chip when its owner cannot serialize it', async () => {
    const sink = vi.fn()
    const inputTriggers = {
      serializeReference: () => Promise.reject(new Error('reference codec unavailable')),
      track: vi.fn(),
    } as unknown as InputTriggerController
    const shell = new SessionInputShell({
      actx: {} as ClientContext,
      inputTriggers: () => inputTriggers,
      defaultSink: sink,
      ...attachmentDeps,
    })
    chip(shell)
    shell.submit()
    await vi.waitFor(() => {
      expect(shell.snapshot.phase).toBe('plain')
    })
    expect(sink).not.toHaveBeenCalled()
    expect(shell.snapshot.draft).toBe('@Research ')
    expect(shell.snapshot.occurrences).toHaveLength(1)
    expect(shell.notices.getSnapshot()).toMatchObject({
      level: 'error',
      text: 'reference codec unavailable',
    })
  })

  it('aborts Host-side preparation when the input shell is disposed', () => {
    let signal: AbortSignal | undefined
    const shell = new SessionInputShell({
      actx: {} as ClientContext,
      defaultSink: (_text, _imageIds, _mode, received) => {
        signal = received
        return new Promise<SubmitOutcome>(() => {})
      },
      ...attachmentDeps,
    })
    shell.setDraft('send this')
    shell.submit()
    expect(signal?.aborted).toBe(false)
    shell.dispose()
    expect(signal?.aborted).toBe(true)
    expect(shell.snapshot.phase).toBe('plain')
    expect(shell.snapshot.draft).toBe('send this')
  })

  it('retains a rejected default message without duplicating its prompt error notice', async () => {
    const shell = new SessionInputShell({
      actx: {} as ClientContext,
      defaultSink: () => Promise.resolve({ kind: 'error' }),
      ...attachmentDeps,
    })
    shell.setDraft('retry this')
    shell.submit()
    await vi.waitFor(() => {
      expect(shell.snapshot.phase).toBe('plain')
    })
    expect(shell.snapshot.draft).toBe('retry this')
    expect(shell.notices.getSnapshot()).toBeNull()
  })
})

describe('submit transaction hardening', () => {
  it('sends one image-only prompt per settlement, ignoring Enter during the round-trip', async () => {
    let settle!: (outcome: SubmitOutcome) => void
    const sink = vi.fn(() => new Promise<SubmitOutcome>((resolve) => { settle = resolve }))
    const shell = new SessionInputShell({
      actx: {} as ClientContext,
      defaultSink: sink,
      ...attachmentDeps,
    })
    expect(shell.addImages(['img-1' as DraftAttachmentId])).toBe(true)
    shell.submit('queue')
    shell.submit('queue')
    expect(sink).toHaveBeenCalledTimes(1)
    settle({ kind: 'success' })
    await vi.waitFor(() => {
      expect(shell.snapshot.imageIds).toEqual([])
    })

    expect(shell.addImages(['img-2' as DraftAttachmentId])).toBe(true)
    shell.submit('queue')
    expect(sink).toHaveBeenCalledTimes(2)
  })

  it('retains an image-only rejection without duplicating its prompt error notice', async () => {
    const sink = vi.fn(() => Promise.resolve<SubmitOutcome>({ kind: 'error' }))
    const shell = new SessionInputShell({
      actx: {} as ClientContext,
      defaultSink: sink,
      ...attachmentDeps,
    })
    const imageId = 'img-1' as DraftAttachmentId
    shell.addImages([imageId])
    shell.submit()
    await Promise.resolve()
    await Promise.resolve()
    expect(shell.snapshot.imageIds).toEqual([imageId])
    expect(shell.notices.getSnapshot()).toBeNull()
  })

  it('re-tracks at the caret when a continuing insert-text splice lands (directory descent)', () => {
    const track = vi.fn()
    const shell = new SessionInputShell({
      actx: {} as ClientContext,
      inputTriggers: () => ({ track } as unknown as InputTriggerController),
      defaultSink: vi.fn(),
      ...attachmentDeps,
    })
    shell.setDraft('@sr')
    const applied = shell.insertText('@src/', { start: 0, end: 3, draftRev: shell.snapshot.draftRev }, true)
    expect(applied).toBe(true)
    expect(shell.snapshot.draft).toBe('@src/')
    expect(track).toHaveBeenCalledWith('@src/', 5, { tier: 'plain' }, shell.snapshot.draftRev)

    track.mockClear()
    shell.insertText(' plain ', { start: 0, end: 0, draftRev: shell.snapshot.draftRev })
    expect(track).not.toHaveBeenCalled()
  })
})
