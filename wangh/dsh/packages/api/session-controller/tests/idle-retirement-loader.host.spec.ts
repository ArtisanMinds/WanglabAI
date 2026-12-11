/** Session lifecycle through the real Loader, durable store, and AgentLoop. */
import { mkdtemp, rm, writeFile } from 'node:fs/promises'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { pathToFileURL } from 'node:url'
import { Context } from '@deepseek-ai/cordis'
import Loader from '@deepseek-ai/cordis-plugin-loader'
import Include from '@deepseek-ai/cordis-plugin-include'
import AgentRegistry from '@deepseek-ai/dsh-agent'
import AgentDefaultModel from '@deepseek-ai/dsh-agent-default-model'
import AgentLoop from '@deepseek-ai/dsh-agent-loop'
import RemoteAccessService from '@deepseek-ai/dsh-api-remote-access'
import TypertGatewayService from '@deepseek-ai/dsh-api-gateway'
import LocalAttachmentStore from '@deepseek-ai/dsh-attachment-local'
import * as Connection from '@deepseek-ai/dsh-client-connection'
import FileUploads from '@deepseek-ai/dsh-client-file-upload'
import CommandRuntime from '@deepseek-ai/dsh-commands'
import LocalCredentials from '@deepseek-ai/dsh-credentials-local'
import LocalFileSystem from '@deepseek-ai/dsh-fs-local'
import LlmRuntime, { LlmAdapter } from '@deepseek-ai/dsh-llm'
import type { GenerateOptions, StreamChunk } from '@deepseek-ai/dsh-llm'
import { SessionId } from '@deepseek-ai/dsh-session'
import SessionStore from '@deepseek-ai/dsh-session-store'
import PersistedSessionDataService from '@deepseek-ai/dsh-session-data-persisted'
import * as JsonlSessionPersistence from '@deepseek-ai/dsh-session-persistence-jsonl'
import SessionProjectionRegistry from '@deepseek-ai/dsh-session-projection'
import SessionProjectionCache from '@deepseek-ai/dsh-session-projection-cache'
import SqliteSessionQuery from '@deepseek-ai/dsh-session-query-sqlite'
import Storage from '@deepseek-ai/dsh-storage'
import * as StorageDomain from '@deepseek-ai/dsh-storage-domain'
import * as JsonStorage from '@deepseek-ai/dsh-storage-json'
import SubagentRuntime from '@deepseek-ai/dsh-subagent'
import * as SubagentSpawn from '@deepseek-ai/dsh-subagent-spawn-in-process'
import SystemPrompt from '@deepseek-ai/dsh-system-prompt'
import ToolRuntime from '@deepseek-ai/dsh-tools'
import * as NativeToolRegistry from '@deepseek-ai/dsh-tool-registry-native'
import * as ToolSubagent from '@deepseek-ai/dsh-tool-subagent'
import TypertRegistry from '@deepseek-ai/dsh-typert-registry'
import WorkingDirectory from '@deepseek-ai/dsh-working-directory'
import WorkspaceRegistry from '@deepseek-ai/dsh-workspace'
import { describe, expect, it, onTestFinished, vi } from 'vitest'
import SessionController from '../src/index.ts'
import type { Config } from '../src/index.ts'
import type { SessionFollowFrame, SessionPromptRequest, SessionRequestId, SessionSummary } from '../src/types.ts'

/** Only the external model transport is scripted; every request runs through the production loop. */
class ReplyAdapter extends LlmAdapter {
  readonly requests: GenerateOptions[] = []
  readonly childGate = Promise.withResolvers<void>()
  childFailure?: Error

  override listModels(provider: string) {
    return Promise.resolve([
      { provider, id: 'default', name: 'Default' },
      { provider, id: 'selected', name: 'Selected' },
      { provider, id: 'child', name: 'Child' },
    ])
  }

  async *stream(options: GenerateOptions): AsyncIterable<StreamChunk> {
    this.requests.push(options)
    if (options.model === 'child') {
      await this.childGate.promise
      if (this.childFailure !== undefined) throw this.childFailure
    }
    const text = `reply-${String(this.requests.length)}`
    yield { type: 'block-start', index: 0, blockType: 'text' }
    yield { type: 'text-delta', index: 0, text }
    yield { type: 'block-end', index: 0, block: { type: 'text', text } }
    yield { type: 'finish', reason: { kind: 'stop' } }
  }
}

async function assembledHost(subagents?: Pick<Config, 'deferSubagentNotificationsWithoutRunBinding'>) {
  const root = await mkdtemp(join(tmpdir(), 'dsh-idle-retirement-'))
  const ctx = new Context()
  const adapter = new ReplyAdapter()
  onTestFinished(async () => {
    vi.useRealTimers()
    adapter.childGate.resolve()
    await ctx.fiber.dispose()
    await rm(root, { recursive: true, force: true })
  })
  const modules = new Map<string, unknown>([
    ['@deepseek-ai/dsh-llm', LlmRuntime],
    ['@deepseek-ai/dsh-session-store', SessionStore],
    ['@deepseek-ai/dsh-session-data-persisted', PersistedSessionDataService],
    ['@deepseek-ai/dsh-session-projection', SessionProjectionRegistry],
    ['@deepseek-ai/dsh-system-prompt', SystemPrompt],
    ['@deepseek-ai/dsh-tools', ToolRuntime],
    ['@deepseek-ai/dsh-tool-registry-native', NativeToolRegistry],
    ['@deepseek-ai/dsh-agent', AgentRegistry],
    ['@deepseek-ai/dsh-storage', Storage],
    ['@deepseek-ai/dsh-storage-json', JsonStorage],
    ['@deepseek-ai/dsh-storage-domain', StorageDomain],
    ['@deepseek-ai/dsh-session-persistence-jsonl', JsonlSessionPersistence],
    ['@deepseek-ai/dsh-session-projection-cache', SessionProjectionCache],
    ['@deepseek-ai/dsh-session-query-sqlite', SqliteSessionQuery],
    ['@deepseek-ai/dsh-workspace', WorkspaceRegistry],
    ['@deepseek-ai/dsh-fs-local', LocalFileSystem],
    ['@deepseek-ai/dsh-attachment-local', LocalAttachmentStore],
    ['@deepseek-ai/dsh-credentials-local', LocalCredentials],
    ['@deepseek-ai/dsh-client-connection', Connection],
    ['@deepseek-ai/dsh-commands', CommandRuntime],
    ['@deepseek-ai/dsh-client-file-upload', FileUploads],
    ['@deepseek-ai/dsh-typert-registry', TypertRegistry],
    ['@deepseek-ai/dsh-api-remote-access', RemoteAccessService],
    ['@deepseek-ai/dsh-api-gateway', TypertGatewayService],
    ['@deepseek-ai/dsh-agent-default-model', AgentDefaultModel],
    ['@deepseek-ai/dsh-agent-loop', AgentLoop],
    ['@deepseek-ai/dsh-api-session-controller', SessionController],
  ])
  if (subagents !== undefined) {
    modules.set('@deepseek-ai/dsh-working-directory', WorkingDirectory)
    modules.set('@deepseek-ai/dsh-subagent', SubagentRuntime)
    modules.set('@deepseek-ai/dsh-subagent-spawn-in-process', SubagentSpawn)
    modules.set('@deepseek-ai/dsh-tool-subagent', ToolSubagent)
  }
  const configs: Record<string, object> = {
    '@deepseek-ai/dsh-storage-json': { root: join(root, 'storage') },
    '@deepseek-ai/dsh-storage-domain': { backend: 'json' },
    '@deepseek-ai/dsh-session-persistence-jsonl': { root: join(root, 'sessions'), compression: 'none' },
    '@deepseek-ai/dsh-session-projection-cache': { writeEveryEvents: 100, writeIntervalMs: 60_000 },
    '@deepseek-ai/dsh-session-query-sqlite': { path: join(root, 'query.sqlite'), openAt: 'never' },
    '@deepseek-ai/dsh-fs-local': { cwd: root },
    '@deepseek-ai/dsh-attachment-local': { dshHome: root },
    '@deepseek-ai/dsh-credentials-local': { dshHome: root, watch: false },
    '@deepseek-ai/dsh-agent-default-model': { provider: 'mock', model: 'default' },
    '@deepseek-ai/dsh-agent-loop': { agents: [] },
    '@deepseek-ai/dsh-api-session-controller': {
      persistSelectedModelAsDefault: false,
      liveAgentIdleTimeoutMinutes: 1, liveAgentReapIntervalSeconds: 1,
      ...subagents,
    },
    '@deepseek-ai/dsh-working-directory': { defaultDirectory: root },
    '@deepseek-ai/dsh-tool-subagent': { provider: 'spawn' },
  }
  const configPath = join(root, 'cordis.yml')
  await writeFile(configPath, JSON.stringify([...modules.keys()].map(name => ({ name, config: configs[name] ?? {} }))))
  ctx.baseUrl = pathToFileURL(root).href + '/'
  await ctx.plugin(Loader)
  ctx.loader.builtins.include = Include
  const internal = ctx.loader.internal
  if (internal === undefined) throw new Error('Loader test requires the running Node module loader')
  ctx.loader.internal = new Proxy(internal, {
    get(target, property, receiver) {
      if (property !== 'import') return Reflect.get(target, property, receiver)
      return async (specifier: string) => {
        if (!modules.has(specifier)) throw new Error(`unexpected Loader import: ${specifier}`)
        return modules.get(specifier)
      }
    },
  })
  await ctx.loader.create({ name: 'cordis:include', config: { path: pathToFileURL(configPath).href } })
  await ctx.loader.await()
  const controller = ctx.get('sessionController')
  if (controller === undefined) throw new Error('Session Controller did not activate through Loader')
  ctx.effect(() => ctx.llm.registerAdapter(['mock'], adapter))
  const added: SessionSummary[] = []
  const removed: SessionId[] = []
  ctx.on('api-session/added', summary => { added.push(summary) })
  ctx.on('api-session/removed', id => { removed.push(id) })
  return { ctx, controller, adapter, root, added, removed }
}

function prompt(sessionId: SessionId, requestId: string, text: string): SessionPromptRequest {
  return { sessionId, requestId: requestId as SessionRequestId, mode: 'queue', content: [{ type: 'text', text }] }
}

async function retire(ctx: Context, sessionId: SessionId): Promise<void> {
  vi.useFakeTimers({ toFake: ['Date'] })
  vi.setSystemTime(Date.now() + 60_001)
  // The interval and AgentHandle disposer are real; only idle age advances.
  await expect.poll(() => ctx.agents.get(sessionId), { timeout: 3_000 }).toBeUndefined()
}

describe('idle retirement real Loader composition', () => {
  it('keeps durable model, history and staged file cold, then resumes once for a retried prompt', async () => {
    const { ctx, controller, adapter, root, added, removed } = await assembledHost()
    const sessionId = SessionId('idle-demand-resume')
    const signal = new AbortController().signal
    await controller.create({ sessionId, cwd: root })
    await controller.selectModel({ sessionId, provider: 'mock', model: 'selected' })
    await controller.prompt(prompt(sessionId, 'first', 'first question'), signal)
    await expect.poll(() => adapter.requests.length).toBe(1)
    await expect.poll(() => ctx.agents.get(sessionId)?.status).toBe('idle')
    expect(adapter.requests).toHaveLength(1)
    const previous = ctx.agents.get(sessionId)
    if (previous === undefined) throw new Error('first Agent was not live')
    const uploaded = await ctx.fileUploads.upload(previous, {
      data: Buffer.from('resident attachment').toString('base64'), name: 'draft.txt',
    }, signal)
    const follower = new AbortController()
    const frames: SessionFollowFrame[] = []
    const followed = (async () => {
      for await (const frame of controller.follow({ address: { kind: 'session', sessionId }, maxMessages: 50 }, follower.signal)) {
        frames.push(frame)
      }
    })()
    onTestFinished(async () => { follower.abort(); await followed })
    await expect.poll(() => frames.length).toBeGreaterThan(0)

    await retire(ctx, sessionId)

    expect(ctx.sessions.get(sessionId)).toBeUndefined()
    expect(removed).toEqual([])
    expect(added.filter(row => row.sessionId === sessionId).at(-1)).toMatchObject({
      agentAvailable: false, projections: { values: { modelSelection: { next: { provider: 'mock', model: 'selected' } } } },
    })
    expect((await controller.list({ sessionIds: [sessionId] }, signal)).items).toMatchObject([
      { sessionId, agentAvailable: false, cwd: root },
    ])
    const preview = await controller.readHistory({ address: { kind: 'session', sessionId } }, signal)
    expect(preview.events.some(record => record.type === 'event' && record.event.type === 'user/message')).toBe(true)
    expect((await controller.projections({ sessionId }, signal))?.values.modelSelection).toMatchObject({
      next: { provider: 'mock', model: 'selected' },
    })
    expect(ctx.agents.get(sessionId)).toBeUndefined()
    expect(adapter.requests).toHaveLength(1)

    const resume = vi.spyOn(ctx.agents, 'resume')
    const continued: SessionPromptRequest = {
      ...prompt(sessionId, 'continued', 'continued draft'),
      content: [{ type: 'text', text: 'continued draft' }, { type: 'file', receiptId: uploaded.receiptId }],
    }
    await Promise.all([controller.prompt(continued, signal), controller.prompt(continued, signal)])
    await expect.poll(() => adapter.requests.length).toBe(2)
    await expect.poll(() => ctx.agents.get(sessionId)?.status).toBe('idle')
    expect(resume).toHaveBeenCalledOnce()
    const current = ctx.agents.get(sessionId)
    if (current === undefined) throw new Error('continued Agent was not live')
    expect(current).not.toBe(previous)
    expect(current.id).toBe(sessionId)
    expect(current.session.header.cwd).toBe(root)
    expect(adapter.requests[1]?.model).toBe('selected')
    expect(ctx.fileUploads.resolve(current, uploaded.receiptId)).toBeUndefined()
    await ctx.sessions.flush(current.session)
    const stored = await ctx.sessionPersistence.open(sessionId, 'read')
    const { events } = await stored.read()
    await stored.close()
    const messages = events.filter(event => event.type === 'user/message')
    expect(messages).toHaveLength(2)
    expect(messages[1]?.data.content).toEqual([
      { type: 'text', text: 'continued draft' }, { type: 'file', attachment: uploaded.file },
    ])
    expect(events.filter(event => event.type === 'request/header').map(event => event.data.header.config.model)).toEqual(['selected', 'selected'])
    await expect.poll(() => frames).toEqual(expect.arrayContaining([
      expect.objectContaining({
        type: 'event',
        event: expect.objectContaining({
          type: 'user/message',
          data: expect.objectContaining({ source: { kind: 'user', rpcId: continued.requestId } }),
        }),
      }),
    ]))
    expect(removed).toEqual([])
  })

  it('still publishes real disposal and refuses missing or writer-held identities', async () => {
    const { ctx, controller, root, removed } = await assembledHost()
    const missing = SessionId('really-removed')
    const owned = await ctx.agents.create({ sessionId: missing, meta: { cwd: root }, agentOptions: { provider: 'mock', model: 'default' } })
    await owned.dispose()
    expect(removed).toEqual([missing])
    const signal = new AbortController().signal
    await expect(controller.prompt(prompt(SessionId('not-found'), 'missing', 'continue'), signal)).rejects.toMatchObject({ code: 'session/not-found' })
    const locked = SessionId('writer-held-after-retirement')
    await controller.create({ sessionId: locked, cwd: root })
    await controller.selectModel({ sessionId: locked, provider: 'mock', model: 'selected' })
    await retire(ctx, locked)
    const writer = await ctx.sessionPersistence.open(locked, 'write')
    try {
      await expect(controller.prompt(prompt(locked, 'locked', 'continue'), signal)).rejects.toMatchObject({ code: 'session/writer-held' })
      expect(ctx.agents.get(locked)).toBeUndefined()
      expect(removed).toEqual([missing])
    } finally {
      await writer.close()
    }
  })
})

describe('child notifications with host run bindings', () => {
  const selection = { provider: 'mock', model: 'selected' }
  const signal = new AbortController().signal

  async function startChild(host: Awaited<ReturnType<typeof assembledHost>>) {
    const { ctx, controller, root } = host
    const sessionId = SessionId('parent-notifications')
    await controller.create({ sessionId, cwd: root })
    await controller.selectTools({ sessionId, tools: ['subagent'], subagentsEnabled: true })
    const parent = ctx.agents.get(sessionId)
    if (parent === undefined) throw new Error('parent Agent was not live')
    const activation = await ctx.subagents.startActivation({
      provider: 'spawn',
      label: 'delegated task',
      parent, prompt: [{ type: 'text', text: 'delegated task' }],
      agentOptions: { provider: 'mock', model: 'child' },
      delivery: 'parent',
      signal,
    })
    const child = ctx.agents.get(activation.childId)
    if (child === undefined) throw new Error('child Agent was not live')
    const notifyParent = () => ctx.subagents.sendMessage(
      child, parent.id, [{ type: 'text', text: 'child progress' }], { signal },
    )
    return { parent, activation, notifyParent }
  }

  it('persists both late notifications and delivers them with the next admitted prompt', async () => {
    const host = await assembledHost({ deferSubagentNotificationsWithoutRunBinding: true })
    const { ctx, controller, adapter } = host
    adapter.childFailure = new Error('child execution failed')
    const { parent, activation, notifyParent } = await startChild(host)
    const sessionId = parent.id
    await controller.bindModel({ sessionId, owner: 'first-run', selection })
    await controller.prompt(prompt(sessionId, 'first', 'first question'), signal)
    await parent.whenIdle()
    expect((await controller.bindModel({ sessionId, owner: 'first-run', selection: null })).applied).toBe(true)

    await notifyParent()
    adapter.childGate.resolve()
    expect((await activation.result).stopReason).toBe('error')
    await parent.whenIdle()
    expect(adapter.requests.filter(request => request.model !== 'child')).toHaveLength(1)
    expect(parent.inbox.nextStep.map(message => message.source.kind)).toEqual(['agent-message', 'subagent-settled'])
    await ctx.sessions.flush(parent.session)
    await using stored = await ctx.sessionPersistence.open(sessionId, 'read')
    const { events } = await stored.read()
    expect(events.filter(event => event.type === 'turn/start')).toHaveLength(1)
    expect(events.filter(event => event.type === 'agent/inbox/spliced')
      .flatMap(event => event.data.inserted.map(message => message.source.kind)))
      .toEqual(expect.arrayContaining(['agent-message', 'subagent-settled']))

    await controller.bindModel({ sessionId, owner: 'next-run', selection })
    await controller.prompt(prompt(sessionId, 'next', 'next question'), signal)
    await parent.whenIdle()
    const requests = adapter.requests.filter(request => request.model !== 'child')
    expect(requests).toHaveLength(2)
    const input = requests[1]?.messages
      .flatMap(message => message.role === 'user'
        ? message.content.flatMap(block => block.type === 'text' ? [block.text] : [])
        : [])
    expect(input).toEqual(expect.arrayContaining([
      'child progress', `Background subagent ${activation.name} failed before it finished.`, 'next question',
    ]))
    expect(parent.inbox.nextStep).toEqual([])
  })

  it.each([
    { mode: 'hosted with an active binding', hosted: true },
    { mode: 'standalone', hosted: false },
  ])('wakes an idle parent for each notification in $mode mode', async ({ hosted }) => {
    const host = await assembledHost(hosted ? { deferSubagentNotificationsWithoutRunBinding: true } : {})
    const { controller, adapter } = host
    const { parent, activation, notifyParent } = await startChild(host)
    if (hosted) {
      await controller.bindModel({ sessionId: parent.id, owner: 'first-run', selection })
      await controller.bindModel({ sessionId: parent.id, owner: 'next-run', selection })
      expect((await controller.bindModel({ sessionId: parent.id, owner: 'first-run', selection: null })).applied).toBe(false)
    }

    await notifyParent()
    await parent.whenIdle()
    expect(adapter.requests.filter(request => request.model !== 'child')).toHaveLength(1)
    adapter.childGate.resolve()
    expect((await activation.result).stopReason).toBe('completed')
    await parent.whenIdle()
    expect(adapter.requests.filter(request => request.model !== 'child')).toHaveLength(2)
    expect(parent.inbox.nextStep).toEqual([])
  })
})
