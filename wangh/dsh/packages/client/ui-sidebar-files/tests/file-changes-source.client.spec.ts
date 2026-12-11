import { expect, it, vi } from 'vitest'
import type { SessionEventLikeEntry, SessionEventWindow } from '@deepseek-ai/dsh-api-session-controller/client'
import type { WorkspaceEdit } from '@deepseek-ai/dsh-client-ui-primitives/client'
import { createFileChangesSource } from '../src/client/file-changes-source.ts'

it('reads only on opening, settled file changes and reload, and releases journal and storage observers on close', () => {
  let entries: SessionEventLikeEntry[] = []
  let revision = 0
  const scans = vi.fn(() => entries)
  let window: SessionEventWindow = { get entries() { return scans() }, revision, hasMore: false, change: { kind: 'replace', entries } }
  let notify: (() => void) | undefined
  let storage: (() => void) | undefined
  const unjournal = vi.fn(), unstorage = vi.fn()
  const journal = { getSnapshot: () => window, subscribe: vi.fn((fn: () => void) => { notify = fn; return unjournal }) }
  let manual: WorkspaceEdit[] = []
  const readManual = vi.fn(() => manual)
  const source = createFileChangesSource(() => journal, readManual, (changed) => { storage = changed; return unstorage }, () => true)
  const append = (entry: SessionEventLikeEntry): void => {
    entries = [...entries, entry]; revision += 1
    window = { get entries() { return scans() }, revision, hasMore: false, change: { kind: 'append', entries: [entry] } }
    notify?.()
  }
  expect(scans).not.toHaveBeenCalled()
  expect(journal.subscribe).not.toHaveBeenCalled()
  expect(source.getSnapshot()).toEqual([])
  const changed = vi.fn()
  const close = source.subscribe(changed)
  const initial = source.getSnapshot()
  for (let seq = 1; seq <= 20; seq++) append({ type: 'transient', event: { type: 'assistant/live-chunk', seq, time: seq, data: {} } } as SessionEventLikeEntry)
  expect(source.getSnapshot()).toBe(initial)
  expect(scans).toHaveBeenCalledTimes(1)
  expect(changed).not.toHaveBeenCalled()
  append({ type: 'event', event: { type: 'tool/call', seq: 21, time: 21, data: { callId: 'write', name: 'write', arguments: '{"file_path":"report.md"}' } } } as SessionEventLikeEntry)
  expect(scans).toHaveBeenCalledTimes(1)
  append({ type: 'event', event: { type: 'tool/result', seq: 22, time: 22, surfaceOp: 'append',
    data: { message: { source: { callId: 'write' } } } } } as SessionEventLikeEntry)
  expect(source.getSnapshot()[0]?.path).toBe('report.md')
  expect(scans).toHaveBeenCalledTimes(2)
  manual = [{ id: 'manual', time: 23, path: 'manual.md', source: 'manual' }]
  storage?.()
  expect(source.getSnapshot()[0]?.path).toBe('manual.md')
  close()
  expect(unjournal).toHaveBeenCalledOnce()
  expect(unstorage).toHaveBeenCalledOnce()
  expect(readManual).toHaveBeenCalledTimes(3)
  manual = [{ id: 'returned', time: 24, path: 'returned.md', source: 'manual' }]
  expect(source.getSnapshot()[0]?.path).toBe('returned.md')
})
