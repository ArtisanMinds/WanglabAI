import { expect, it } from 'vitest'
import type { SessionEventLikeEntry } from '@deepseek-ai/dsh-api-session-controller/client'
import { collectFileChanges } from '../src/client/file-changes.ts'

/** Only the durable fields consumed by the file-history projection are needed in this fixture. */
function entries(meta?: unknown, name = 'write', args: object = { file_path: 'draw_cat.py' }, failed = false): SessionEventLikeEntry[] {
  return [
    { event: { type: 'tool/call', seq: 1, time: 1, data: { callId: 'c', name, arguments: JSON.stringify(args) } } },
    { event: { type: 'tool/result', seq: 2, time: 2, surfaceOp: 'append', data: { meta,
      message: { isError: failed, source: { callId: 'c' } } } } },
  ] as SessionEventLikeEntry[]
}

it('keeps old successful operations without pretending their missing metadata exceeded a limit', () => {
  expect(collectFileChanges(entries())).toEqual([{ id: '2', time: 2, path: 'draw_cat.py', source: 'tool' }])
})

it('uses actual applied hunks when retained by the tool result', () => {
  const diffs = [{ path: 'draw_cat.py', oldText: 'colour = "red"', newText: 'colour = "tan"' }]
  expect(collectFileChanges(entries({ diffs }))).toEqual([{ id: '2:draw_cat.py', time: 2,
    path: 'draw_cat.py', source: 'tool', diffs }])
})

it('does not claim failed writes, unchanged overwrites, or file reads changed a file', () => {
  expect(collectFileChanges(entries(undefined, 'write', { file_path: 'draw_cat.py' }, true))).toEqual([])
  expect(collectFileChanges(entries({ diffs: [], operation: 'update' }))).toEqual([])
  expect(collectFileChanges(entries(undefined, 'str_replace_editor', { path: 'draw_cat.py', command: 'view' }))).toEqual([])
})
