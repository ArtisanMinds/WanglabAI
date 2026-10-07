/** Sidebar references address one Session and preserve its editor selection. */
import { Context } from '@deepseek-ai/cordis'
import { expect, it, vi } from 'vitest'
import type { SessionId } from '@deepseek-ai/dsh-session/types'
import { SessionInputShell } from '@deepseek-ai/dsh-client-ui-conversation/src/client/input/facade.ts'
import { insertWorkspaceReference } from '../src/client/reference.ts'

it('inserts file and folder references at the captured caret in the tree Session only', () => {
  const ctx = new Context()
  const scope = ctx.extend({})
  const shell = new SessionInputShell({ actx: scope, defaultSink: vi.fn(), commandAttachments: {
    serialize: async () => [], release: () => {}, unsupportedNotice: () => '',
  } })
  const focus = vi.fn()
  const sessionId = 'tree-session' as SessionId
  ctx.provide('sessions', { binding: (id: SessionId) => id === sessionId ? { ctx: scope } : undefined,
    list: { getSnapshot: () => ({ byId: { [sessionId]: { cwd: '/work' } } }) } } as never)
  ctx.provide('conversation', { input: { for: () => ({ focus }) } } as never)
  scope.on('slash/input-insert-reference', req => shell.insertReference(req.reference, req.span) ? true : undefined)
  try {
    shell.setDraft('hello world')
    expect(insertWorkspaceReference(ctx, sessionId, '/work/read me.md', false, { start: 6, end: 6, draftRev: shell.snapshot.draftRev })).toBe(true)
    expect(shell.snapshot.draft).toBe('hello @"read me.md" world')
    expect(shell.snapshot.occurrences[0]).toMatchObject({ source: 'reference', appearance: 'file', label: 'read me.md' })
    expect(insertWorkspaceReference(ctx, sessionId, '/work/my folder', true, shell.actions.captureInsertion())).toBe(true)
    expect(shell.snapshot.draft).toContain('@"my folder/"')
    expect(shell.snapshot.occurrences[1]).toMatchObject({ appearance: 'folder', label: 'my folder/' })
    expect(insertWorkspaceReference(ctx, sessionId, '/private/hash-id/report.txt', false, shell.actions.captureInsertion(), 'report.txt')).toBe(true)
    expect(shell.snapshot.draft).toContain('@/private/hash-id/report.txt')
    expect(shell.snapshot.occurrences[2]).toMatchObject({ appearance: 'file', label: 'report.txt' })
    expect(insertWorkspaceReference(ctx, sessionId, '/private/hash-id', true, shell.actions.captureInsertion(), 'Previous conversation')).toBe(true)
    expect(shell.snapshot.occurrences[3]).toMatchObject({ appearance: 'folder', label: 'Previous conversation/' })
    const previous = shell.snapshot.draft
    expect(insertWorkspaceReference(ctx, 'other' as SessionId, '/work/other', false, shell.actions.captureInsertion())).toBe(false)
    expect(insertWorkspaceReference(ctx, sessionId, '', false, shell.actions.captureInsertion())).toBe(false)
    expect(shell.snapshot.draft).toBe(previous)
    expect(focus).toHaveBeenCalledTimes(4)
  } finally { shell.dispose() }
})
