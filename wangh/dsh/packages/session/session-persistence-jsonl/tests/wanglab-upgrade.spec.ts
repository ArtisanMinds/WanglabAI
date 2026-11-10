import { Context } from '@deepseek-ai/cordis'
import { SessionId } from '@deepseek-ai/dsh-session'
import * as JsonlSessionPersistence from '../src/index.ts'
import { compressZstdFrame } from '../src/zstd.ts'
import { afterEach, describe, expect, it } from 'vitest'
import { mkdir, mkdtemp, readFile, readdir, rm, writeFile } from 'node:fs/promises'
import { tmpdir } from 'node:os'
import { join } from 'node:path'

const disposers: (() => Promise<void>)[] = []
afterEach(async () => { await Promise.all(disposers.splice(0).map(dispose => dispose())) })
const user = { id: 'u', role: 'user', source: { kind: 'user' }, content: [{ type: 'text', text: 'prompt' }] }
const message = { id: 'a', role: 'assistant', source: { kind: 'model', provider: 'provider', model: 'model', reasoningEffort: 'high' }, content: [{ type: 'text', text: 'original code' }] }
const usage = { inputTokens: 100, outputTokens: 30, cacheReadTokens: 80, cacheWriteTokens: 10 }
function row(type: string, data: object, extra: object = {}) { return { type, data, ...extra } }
function turn(imported = false) {
  const users = [row('user/message', user, { surfaceOp: 'append' })]
  const step = row('step/start', { turn: 1, step: 1 })
  return [row('turn/start', { turn: 1 }), ...(imported ? [...users, step] : [step, ...users]),
    row('assistant/message', { turn: 1, step: 1, message, usage }, { surfaceOp: 'append' }),
    row('step/end', { turn: 1, step: 1 }), row('turn/end', { turn: 1, reason: { kind: 'completed' } })]
}
async function fixture(id: string, input: object[], compression: 'none' | 'zstd') {
  const root = await mkdtemp(join(tmpdir(), 'wanglab-upgrade-'))
  const ctx = new Context()
  disposers.push(async () => { await ctx.fiber.dispose(); await rm(root, { recursive: true, force: true }) })
  await ctx.plugin(JsonlSessionPersistence, { root, compression })
  const directory = join(root, '_no-cwd', id)
  await mkdir(directory, { recursive: true })
  const source = join(directory, compression === 'zstd' ? 'session.jsonl.zstd' : 'session.jsonl')
  const header = JSON.stringify({ type: 'session', version: 0, id, createdAt: 1, delegationDepth: 0 }) + '\n'
  const body = input.map((event, seq) => JSON.stringify({ ...event, seq, time: 100 + seq }) + '\n').join('')
  const bytes = compression === 'zstd'
    ? Buffer.concat([await compressZstdFrame(header), await compressZstdFrame(body)])
    : Buffer.from(header + body)
  await writeFile(source, bytes)
  return { ctx, source, bytes, directory }
}

describe.each(['none', 'zstd'] as const)('WangH historical Session upgrade (%s)', compression => {
  it('retains saved code, original usage, effort, and both correction references', async () => {
    const edit = { ...message, content: [{ type: 'text', text: 'saved code' }] }
    const input = [...turn(), row('assistant/text-edit', { turn: 1, step: 1, messageSeq: 3, message: edit }),
      row('assistant/message', { turn: 1, step: 1, message: edit, textEditSeq: 6 },
        { surfaceOp: { op: 'replace', start: 3, end: 3 }, sourceEventSeqs: [3] })]
    const f = await fixture('saved-code', input, compression)
    const reader = await f.ctx.sessionPersistence.open(SessionId('saved-code'), 'read')
    const read = await reader.read()
    await reader.close()
    const original = read.events.find(event => event.type === 'assistant/message' && event.surfaceOp === 'append')!
    const correction = read.events.find(event => event.type === 'assistant/text-edit')!
    const replacement = read.events.at(-1)!
    expect(original.data).toMatchObject({ usage, message })
    expect(correction.data).toMatchObject({ messageSeq: original.seq, message: edit })
    expect(replacement).toMatchObject({ sourceEventSeqs: [original.seq], data: { textEditSeq: correction.seq, message: edit, stream: [] } })
    expect(read.events.filter(event => event.type === 'assistant/message' && event.data.usage !== undefined)).toHaveLength(1)
    expect((await readdir(f.directory)).filter(name => name.includes('.jsonl'))).toHaveLength(1)
    const writer = await f.ctx.sessionPersistence.open(SessionId('saved-code'), 'write')
    await writer.close()
    expect(await readFile(f.source)).toEqual(f.bytes)
    expect((await readdir(f.directory)).filter(name => name.includes('.jsonl'))).toHaveLength(2)
  })

  it('preserves explicit tool consent without granting it to legacy selections', async () => {
    const selections = [row('tool/selection', { tools: ['read'] }),
      row('tool/selection', { tools: ['read', 'bash'], source: 'user', subagentsEnabled: false }),
      row('skill/selection', { skills: [], source: 'user' })]
    const f = await fixture('tools', [...selections, ...turn()], compression)
    const reader = await f.ctx.sessionPersistence.open(SessionId('tools'), 'read')
    const read = await reader.read()
    await reader.close()
    expect(read.events.slice(0, 3).map(event => event.data)).toEqual(selections.map(event => event.data))
    expect(await readFile(f.source)).toEqual(f.bytes)
  })

  it('adds only an empty preparation step to recognized legacy imports', async () => {
    const id = 'history-060-01234567-89ab-cdef-0123-456789abcdef'
    const input = turn(true)
    const f = await fixture(id, input, compression)
    const reader = await f.ctx.sessionPersistence.open(SessionId(id), 'read')
    const read = await reader.read()
    await reader.close()
    expect(read.events.filter(event => event.type === 'system/message')).toMatchObject([{ data: { message: { content: [] } } }])
    expect(read.events.find(event => event.type === 'user/message')).toMatchObject({ time: 101, data: user })
    expect(read.events.find(event => event.type === 'assistant/message')).toMatchObject({ time: 103, data: { step: 2, usage, message } })
    expect(await readFile(f.source)).toEqual(f.bytes)
  })

  it('refuses forged edits that modify non-text content without publishing a successor', async () => {
    const invalid = { ...message, source: { ...message.source, model: 'different' } }
    const f = await fixture('forged-edit', [...turn(), row('assistant/text-edit', { turn: 1, step: 1, messageSeq: 3, message: invalid })], compression)
    await expect(f.ctx.sessionPersistence.open(SessionId('forged-edit'), 'write')).rejects.toThrow('identity or source')
    expect(await readFile(f.source)).toEqual(f.bytes)
    expect((await readdir(f.directory)).filter(name => name.includes('.jsonl'))).toHaveLength(1)
  })
})
