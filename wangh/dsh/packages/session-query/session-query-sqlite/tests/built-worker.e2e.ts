/** Plain-Node smoke for the packaged search service and its database Worker. */
import { existsSync } from 'node:fs'
import { execFile } from 'node:child_process'
import { promisify } from 'node:util'
import { fileURLToPath } from 'node:url'
import { describe, expect, it } from 'vitest'

const root = fileURLToPath(new URL('..', import.meta.url))
const built = ['lib/index.js', 'lib/worker.cjs'].every(path => existsSync(`${root}/${path}`))

describe.skipIf(!built)('packaged search Worker', () => {
  it('loads, searches, and closes without a TypeScript loader', async () => {
    const script = `
      import { Context } from '@deepseek-ai/cordis'
      import SessionStore from '@deepseek-ai/dsh-session'
      import SessionProjectionRegistry from '@deepseek-ai/dsh-session-projection'
      import SqliteSessionQueryEngine from './lib/index.js'
      const ctx = new Context()
      try {
        await ctx.plugin(SessionStore)
        await ctx.plugin(SessionProjectionRegistry)
        await ctx.plugin(SqliteSessionQueryEngine, { path: ':memory:' })
        const session = ctx.sessions.create('built-search', { seed: [{
          type: 'user/message', seq: 0, time: 1, surfaceOp: 'append',
          data: { id: 'built-message', role: 'user', source: { kind: 'user' }, content: [{ type: 'text', text: 'packaged needle' }] },
        }] })
        const result = await ctx.sessionQuery.searchSessions({ query: 'needle' })
        console.log(JSON.stringify(result.items.map(item => item.header.id)))
        await ctx.sessionQuery.close()
      } finally {
        await ctx.fiber.dispose()
      }
    `
    const { stdout } = await promisify(execFile)(process.execPath, ['--input-type=module', '-e', script], {
      cwd: root, env: { ...process.env, NODE_OPTIONS: '', NODE_PATH: '' }, timeout: 30_000,
    })
    expect(JSON.parse(stdout.trim())).toEqual(['built-search'])
  })
})
