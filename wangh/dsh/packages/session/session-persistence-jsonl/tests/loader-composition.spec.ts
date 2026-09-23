/** Real Loader replay of an ordinary conversation after its storage owner restarts. */
import { mkdtemp, rm, writeFile } from 'node:fs/promises'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { pathToFileURL } from 'node:url'
import { expect, it } from 'vitest'
import { Context } from '@deepseek-ai/cordis'
import Loader from '@deepseek-ai/cordis-plugin-loader'
import Include from '@deepseek-ai/cordis-plugin-include'
import SessionStore, { SessionId } from '@deepseek-ai/dsh-session'
import JsonlSessionPersistence from '@deepseek-ai/dsh-session-persistence-jsonl'
import { appendLog, oneTurnLog } from '../../session-persistence/tests/contract.ts'

async function load(root: string): Promise<Context> {
  const ctx = new Context()
  ctx.baseUrl = pathToFileURL(root).href + '/'
  await ctx.plugin(Loader)
  ctx.loader.builtins.include = Include
  const modules = new Map<string, unknown>([
    ['@deepseek-ai/dsh-session', SessionStore],
    ['@deepseek-ai/dsh-session-persistence-jsonl', JsonlSessionPersistence],
  ])
  ctx.loader.internal = {
    version: 'v2',
    async import(specifier: string) {
      if (!modules.has(specifier)) throw new Error(`unexpected Loader import: ${specifier}`)
      return modules.get(specifier)
    },
  } as unknown as NonNullable<typeof ctx.loader.internal>
  await ctx.loader.create({ name: 'cordis:include', config: { path: pathToFileURL(join(root, 'cordis.yml')).href } })
  await ctx.loader.await()
  return ctx
}

it('replays the saved messages through the loaded JSONL provider after metadata discovery', async () => {
  const root = await mkdtemp(join(tmpdir(), 'dsh-history-loader-'))
  let ctx: Context | undefined
  try {
    await writeFile(join(root, 'cordis.yml'), [
      "- name: '@deepseek-ai/dsh-session'",
      "- name: '@deepseek-ai/dsh-session-persistence-jsonl'",
      '  config:',
      `    root: ${JSON.stringify(join(root, 'sessions'))}`,
      '    compression: none',
      '',
    ].join('\n'))
    ctx = await load(root)
    const session = ctx.sessions.create(SessionId('ordinary-history'), { meta: { cwd: '/owner/workspace' } })
    appendLog(session, oneTurnLog())
    await ctx.sessions.flush(session)
    await ctx.fiber.dispose()

    ctx = await load(root)
    const listed = await ctx.sessionPersistence.list(undefined, [session.id])
    expect(listed.map(header => header.id)).toEqual([session.id])
    const replay = await ctx.sessionPersistence.inspect(session.id)
    const transcript = replay.events.flatMap(event => {
      const message = event.type === 'user/message' ? event.data
        : event.type === 'assistant/message' ? event.data.message : undefined
      return message === undefined ? [] : [{
        role: message.role,
        text: message.content.flatMap(block => block.type === 'text' ? [block.text] : []).join(''),
      }]
    })
    expect(transcript).toMatchInlineSnapshot(`
      [
        {
          "role": "user",
          "text": "hi",
        },
        {
          "role": "assistant",
          "text": "hello",
        },
      ]
    `)
    expect(ctx.sessions.list()).toEqual([])
  } finally {
    await ctx?.fiber.dispose()
    await rm(root, { recursive: true, force: true })
  }
})
