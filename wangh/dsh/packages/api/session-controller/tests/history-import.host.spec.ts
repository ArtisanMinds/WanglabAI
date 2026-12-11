/** WebUI history projection through the real released catalog and JSONL writer. */
import { mkdtemp, rm } from 'node:fs/promises'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { Context } from '@deepseek-ai/cordis'
import { SESSION_FORMAT_VERSION, SessionId } from '@deepseek-ai/dsh-session'
import SessionStore from '@deepseek-ai/dsh-session-store'
import * as JsonlSessionPersistence from '@deepseek-ai/dsh-session-persistence-jsonl'
import { describe, expect, it, onTestFinished } from 'vitest'
import { SessionHistoryImporter } from '../src/history-import.ts'
import type { SessionImportHistoryRequest } from '../src/types.ts'

async function fixture(): Promise<Context> {
  const root = await mkdtemp(join(tmpdir(), 'wangh-history-import-'))
  const ctx = new Context()
  onTestFinished(async () => {
    await ctx.fiber.dispose()
    await rm(root, { recursive: true, force: true })
  })
  await ctx.plugin(SessionStore)
  await ctx.plugin(JsonlSessionPersistence, { root, compression: 'none' })
  return ctx
}

/** Exact event layout produced by Python history_events for one completed turn. */
function request(withImage = false, interrupted = false, text = 'Original prompt'): SessionImportHistoryRequest {
  return {
    sessionId: SessionId('history-060-fixture-import'), cwd: '/workspace/original',
    agentPreset: 'minimal', formatVersion: 0, createdAt: 1000,
    events: [
      { type: 'turn/start', seq: 0, time: 1000, data: { turn: 1 } },
      { type: 'user/message', seq: 1, time: 1000, surfaceOp: 'append', data: {
        id: 'fixture-user', role: 'user', content: [{ type: 'text', text },
          ...withImage ? [{ type: 'image', attachment: {
            attachmentId: 'openwebui:fixture-user:fixture-file', mediaType: 'image/png',
            bytes: 68, width: 1, height: 1, name: 'original.png',
          } }] : [],
        ],
        source: { kind: 'user' },
      } },
      { type: 'step/start', seq: 2, time: 2000, data: { turn: 1, step: 1 } },
      { type: 'assistant/message', seq: 3, time: 2000, surfaceOp: 'append', data: {
        turn: 1, step: 1, ...interrupted ? { interrupted: true } : {},
        message: { id: 'fixture-answer', role: 'assistant',
          content: [{ type: 'text', text: 'Original completed answer' }],
          source: { kind: 'model', provider: 'openwebui', model: 'original-model' },
        },
      } },
      { type: 'step/end', seq: 4, time: 2000, data: { turn: 1, step: 1 } },
      { type: 'turn/end', seq: 5, time: 2000, data: { turn: 1,
        reason: { kind: interrupted ? 'interrupted' : 'completed' } } },
    ],
  }
}

describe('WebUI history importer', () => {
  it('restores released v0 projection and reopens the current durable log without an Agent', async () => {
    const ctx = await fixture()
    const imported = request()
    await new SessionHistoryImporter(ctx).import(imported, new AbortController().signal)
    await using handle = await ctx.sessionPersistence.open(imported.sessionId, 'read')
    const { events } = await handle.read(0)
    expect(handle.header).toMatchObject({ version: SESSION_FORMAT_VERSION,
      id: imported.sessionId, cwd: imported.cwd, agentPreset: 'minimal', createdAt: 1000 })
    expect(events.filter(event => event.type === 'user/message' || event.type === 'assistant/message'))
      .toHaveLength(2)
    expect(JSON.stringify(events)).toContain('Original prompt')
    expect(JSON.stringify(events)).toContain('Original completed answer')
    expect(JSON.stringify(events)).toContain('original-model')
    expect(events.at(-1)).toMatchObject({ type: 'turn/end', data: { reason: { kind: 'completed' } } })
    expect(ctx.sessions.get(imported.sessionId)).toBeUndefined()
  })

  it('retries the same persisted projection without appending it twice and rejects conflicting history', async () => {
    const ctx = await fixture()
    const importer = new SessionHistoryImporter(ctx)
    const imported = request()
    const signal = new AbortController().signal
    await importer.import(imported, signal)
    await importer.import(imported, signal)
    {
      await using handle = await ctx.sessionPersistence.open(imported.sessionId, 'read')
      const { events } = await handle.read(0)
      expect(events.filter(event => event.type === 'assistant/message')).toHaveLength(1)
    }
    const changed = { ...imported, cwd: '/workspace/other' }
    await expect(importer.import(changed, signal)).rejects.toMatchObject({
      code: 'session/history-conflict',
    })
  })

  it('retains the original saved image reference and interrupted turn reason', async () => {
    const ctx = await fixture()
    const imported = request(true, true)
    await new SessionHistoryImporter(ctx).import(imported, new AbortController().signal)
    await using handle = await ctx.sessionPersistence.open(imported.sessionId, 'read')
    const { events } = await handle.read(0)
    expect(JSON.stringify(events)).toContain('openwebui:fixture-user:fixture-file')
    expect(JSON.stringify(events)).toContain('original.png')
    expect(events.at(-1)).toMatchObject({ type: 'turn/end', data: { reason: { kind: 'interrupted' } } })
  })

  it('persists and reads a historical conversation larger than the image budget', async () => {
    const ctx = await fixture()
    const content = 'x'.repeat(20 * 1024 * 1024 + 1)
    const imported = request(false, false, content)

    await new SessionHistoryImporter(ctx).import(imported, new AbortController().signal)
    await using handle = await ctx.sessionPersistence.open(imported.sessionId, 'read')
    const { events } = await handle.read(0)
    const restored = events.find(event => event.type === 'user/message')
    expect(restored?.type === 'user/message' ? restored.data.content : undefined)
      .toEqual([{ type: 'text', text: content }])
  })
})
