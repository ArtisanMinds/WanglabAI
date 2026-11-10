import { expect, it } from 'vitest'
import type { SessionEventLikeEntry } from '@deepseek-ai/dsh-api-session-controller/client'
import { SessionSeq } from '@deepseek-ai/dsh-session/types'
import type { PtcDispatchEventData } from '@deepseek-ai/dsh-tool-executor-ptc/types'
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

it('collects local PTC settlements with parsed arguments even when their start is outside the loaded window', () => {
  const rootCallId = 'root' as PtcDispatchEventData['rootCallId']
  const dispatch = (seq: number, name: string, args: object, isError = false): SessionEventLikeEntry => ({ type: 'event', event: {
    type: 'tool/ptc-dispatch', seq: SessionSeq(seq), time: seq,
    data: { rootCallId, parentCallId: rootCallId, subCallId: `sub-${seq}` as PtcDispatchEventData['subCallId'],
      name, arguments: args, isError, content: [] },
  } })
  const records = collectFileChanges([
    dispatch(3, 'write', { file_path: 'report.md', content: 'new text is not an old version' }),
    dispatch(4, 'edit', { file_path: 'report.md' }, true),
    dispatch(5, 'str_replace_editor', { path: 'report.md', command: 'view' }),
    dispatch(6, 'read', { file_path: 'report.md' }),
    { type: 'event', event: { type: 'tool/ptc-dispatch-start', seq: 7, time: 7,
      data: { name: 'write', arguments: { file_path: 'unfinished.md' } } } } as SessionEventLikeEntry,
  ])
  expect(records).toEqual([{ id: '3', time: 3, path: 'report.md', source: 'tool' }])
})
