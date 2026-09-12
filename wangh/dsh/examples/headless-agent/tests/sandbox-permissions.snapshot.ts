/** Ordinary filesystem tool calls retain confinement in a real Loader composition. */

import { readFile, writeFile } from 'node:fs/promises'
import { join } from 'node:path'
import { fileURLToPath } from 'node:url'
import { normalizeStdout } from '@deepseek-ai/dsh-acp-snapshot'
import { CallId } from '@deepseek-ai/dsh-llm'
import type { ReplayEntry } from '@deepseek-ai/dsh-llm-replay'
import { LOADER_SMOKE_TEST_TIMEOUT_MS, runLoaderSmoke } from '@deepseek-ai/dsh-loader-smoke'
import type { SessionEvent } from '@deepseek-ai/dsh-session'
import { expect, it } from 'vitest'

const configPath = fileURLToPath(new URL('./fixtures/sandbox-permissions/cordis.yml', import.meta.url))
const binScript = fileURLToPath(new URL('./fixtures/headless-driver.ts', import.meta.url))
const tsconfigPath = fileURLToPath(new URL('../../../tsconfig.json', import.meta.url))
const expectedPath = fileURLToPath(new URL('./snapshots/sandbox-permissions/model.expected.json', import.meta.url))

it('creates and edits under standing permissions while rejecting unapproved widening', async () => {
  const calls = [
    { name: 'write', args: { file_path: 'sample.txt', content: 'before', sandbox_permissions: 'use_default', justification: '' } },
    { name: 'edit', args: { file_path: 'sample.txt', old_string: 'before', new_string: 'after', sandbox_permissions: 'workspace-write', justification: '' } },
    { name: 'write', args: { file_path: 'blank.txt', content: 'blocked', sandbox_permissions: 'danger-full-access', justification: '' } },
    { name: 'write', args: { file_path: 'unapproved.txt', content: 'blocked', sandbox_permissions: 'danger-full-access', justification: 'This operation needs access outside the workspace.' } },
  ]
  const script: ReplayEntry[] = calls.map(({ name, args }, index) => ({
    kind: 'chunks',
    chunks: [
      { type: 'block-start', index: 0, blockType: 'tool-call' },
      { type: 'block-end', index: 0, block: { type: 'tool-call', id: CallId(`call-${index}`), name, arguments: JSON.stringify(args) } },
      { type: 'finish', reason: { kind: 'tool-calls' } },
    ],
  }))
  script.push({
    kind: 'chunks',
    chunks: [
      { type: 'block-start', index: 0, blockType: 'text' },
      { type: 'text-delta', index: 0, text: 'Done.' },
      { type: 'block-end', index: 0, block: { type: 'text', text: 'Done.' } },
      { type: 'finish', reason: { kind: 'stop' } },
    ],
  })
  let cwd = ''
  const result = await runLoaderSmoke({
    label: 'sandbox permission defaults',
    tempDirPrefix: 'dsh-sandbox-permissions-',
    binScript,
    libBinScript: binScript,
    configPath,
    binArgs: [configPath, 'Create sample.txt, edit it, and verify the permission results.'],
    tsconfigPath,
    env: { DSH_SNAPSHOT_FILE: './replay.json', DSH_SNAPSHOT_OVERRIDE: './replay.json' },
    prepare: async (runCwd) => {
      cwd = runCwd
      await writeFile(join(runCwd, 'replay.json'), JSON.stringify(script))
    },
    inspect: async (runCwd) => {
      expect(await readFile(join(runCwd, 'sample.txt'), 'utf8')).toBe('after')
      for (const denied of ['blank.txt', 'unapproved.txt']) {
        await expect(readFile(join(runCwd, denied), 'utf8')).rejects.toMatchObject({ code: 'ENOENT' })
      }
    },
  })
  expect(result.stderr).toBe('')
  const records = result.stdout.trimEnd().split('\n').map(line => JSON.parse(line) as { type: string; event?: SessionEvent; output?: string })
  expect(records.at(-1)).toMatchObject({ type: 'result', output: 'Done.' })
  const events = records.flatMap(record => record.event === undefined ? [] : [record.event])
  const header = events.find(event => event.type === 'request/header')
  if (header?.type !== 'request/header') throw new Error('missing assembled model request')
  const tools = header.data.header.tools?.filter(tool => tool.name === 'write' || tool.name === 'edit')
  expect(tools).toHaveLength(2)
  const results = events.filter(event => event.type === 'tool/result').map(event => event.data.message.content[0])
  expect(results.map(result => result.isError)).toEqual([false, false, true, true])
  expect(events.some(event => event.type === 'approval/asked')).toBe(false)
  const normalized = normalizeStdout(JSON.stringify({ tools, results }), { sessionIds: [], cwd })
  const transcript = JSON.stringify(JSON.parse(normalized), null, 2) + '\n'
  await expect(transcript).toMatchFileSnapshot(expectedPath)
}, LOADER_SMOKE_TEST_TIMEOUT_MS)
