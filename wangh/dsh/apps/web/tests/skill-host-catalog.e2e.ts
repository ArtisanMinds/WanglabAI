import { mkdir, writeFile } from 'node:fs/promises'
import { join } from 'node:path'
import { fileURLToPath } from 'node:url'
import { afterEach, expect, it, vi } from 'vitest'
import { RpcId } from '@deepseek-ai/dsh-host-apiproxy'
import { SessionId } from '@deepseek-ai/dsh-session'
import type {} from '@deepseek-ai/dsh-fs'
import type {} from '@deepseek-ai/dsh-skill'
import {
  assertFixtureInventory,
  compareOrRefreshGolden,
  launchWebScaffold,
  webSnapshotMode,
  type WebScaffold,
} from './scaffold.ts'

const SNAPSHOT_DIR = fileURLToPath(new URL('./snapshots/skill-host-catalog', import.meta.url))
let scaffold: WebScaffold | undefined

afterEach(async () => {
  vi.restoreAllMocks()
  await scaffold?.close()
  scaffold = undefined
})

async function writeSkill(root: string, name: string, description: string): Promise<void> {
  const directory = join(root, name)
  await mkdir(directory, { recursive: true })
  await writeFile(join(directory, 'SKILL.md'), [
    '---',
    `name: ${name}`,
    `description: ${description}`,
    'disable-model-invocation: true',
    '---',
    '',
    `Instructions for ${name}.`,
    '',
  ].join('\n'))
}

it('serves bundled skills in cold Chat and Work sessions before an executor route exists', async () => {
  scaffold = await launchWebScaffold()
  const { ctx, workspaceCwd } = scaffold
  const bundled = join(workspaceCwd, '.bundled-skills')
  await writeSkill(bundled, 'paper-write', 'Write research papers')
  await writeSkill(bundled, 'patent-write', 'Write patents')

  // The Worker filesystem proxy cannot resolve workspace paths before a run.
  // Keep the shipped Loader, presets, registry, and host file reads real.
  const executor = vi.spyOn(ctx.fs, 'resolve').mockRejectedValue(
    new Error('wanglab-executor-fs: no active Wanglab AgentRun route'),
  )
  const modes: Record<string, unknown> = {}
  for (const agentPreset of ['minimal', 'standard']) {
    const sessionId = SessionId(`cold-skills-${agentPreset}`)
    ctx.sessions.create(sessionId, {
      meta: { cwd: workspaceCwd, agentPreset },
    })
    const response = await ctx.apiProxy.skills.list({
      rpcId: RpcId(`skills-${agentPreset}`),
      payload: { sessionId },
    })
    if (!response.result.ok) throw new Error(response.result.error.message)
    expect(response.result.value.skills.map(skill => skill.name)).toEqual(
      agentPreset === 'minimal' ? [] : ['paper-write', 'patent-write'],
    )
    expect(response.result.value.skills.every(skill => !skill.modelInvocable && skill.userInvocable)).toBe(true)
    expect(ctx.agents.get(sessionId)).toBeUndefined()
    modes[agentPreset] = response.result.value
  }
  expect(executor).toHaveBeenCalled()
  expect((await ctx.skills.get('paper-write', { cwd: workspaceCwd }))?.content).toBe('Instructions for paper-write.')
  await compareOrRefreshGolden(
    join(SNAPSHOT_DIR, 'catalog.expected.json'), JSON.stringify(modes, null, 2), webSnapshotMode(),
  )

  executor.mockRestore()
  await writeSkill(join(workspaceCwd, '.agents', 'skills'), 'paper-write', 'Project paper instructions')
  const ready = await ctx.skills.snapshot({ cwd: workspaceCwd })
  expect(ready.complete).toBe(true)
  expect(ready.skills.map(skill => [skill.name, skill.description, skill.source])).toEqual([
    ['paper-write', 'Project paper instructions', 'project-agents'],
    ['patent-write', 'Write patents', 'bundled'],
  ])
  await assertFixtureInventory(SNAPSHOT_DIR, ['catalog.expected.json'])
}, 120_000)
