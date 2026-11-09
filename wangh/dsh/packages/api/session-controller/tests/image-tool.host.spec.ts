import { Context } from '@deepseek-ai/cordis'
import AgentRegistry, { type Agent } from '@deepseek-ai/dsh-agent'
import { agentPresetProjectionDefinition } from '@deepseek-ai/dsh-agent-preset-registry'
import SessionStore, { SessionId } from '@deepseek-ai/dsh-session'
import { bindScopeParent, createScope, type Scope } from '@deepseek-ai/dsh-scope'
import SystemPrompt from '@deepseek-ai/dsh-system-prompt'
import ToolRuntime from '@deepseek-ai/dsh-tools'
import { ToolCallId } from '@deepseek-ai/dsh-llm'
import { AttachmentError } from '@deepseek-ai/dsh-attachment'
import TypertRegistry from '@deepseek-ai/dsh-typert-registry'
import { RemoteError } from '@deepseek-ai/dsh-typert-protocol'
import { afterEach, expect, it, vi } from 'vitest'
import { ApiSessionAgentController } from '../src/agent.ts'
import { IMAGE_GENERATION_SKILL, imageToolContent } from '../src/image-tool.ts'
import { installModelSelectionProjection } from '../src/model-selection-projection.ts'
import { installSessionReadTestServices } from './test-remote.ts'

const roots: Context[] = []
afterEach(async () => {
  vi.unstubAllGlobals()
  await Promise.all(roots.splice(0).map(ctx => ctx.fiber.dispose()))
})

async function harness() {
  const ctx = new Context()
  roots.push(ctx)
  await ctx.plugin(TypertRegistry)
  await ctx.plugin(SessionStore)
  await ctx.plugin(AgentRegistry)
  await ctx.plugin(SystemPrompt)
  await ctx.plugin(ToolRuntime)
  installSessionReadTestServices(ctx)
  ctx.sessionProjections.register(agentPresetProjectionDefinition)
  installModelSelectionProjection(ctx)
  ctx.provide('agentDefaultModel', {
    currentSelection: () => ({ provider: 'fixture', model: 'fixture-model' }),
    saveSelection: () => Promise.resolve(),
  } as never)
  ctx.provide('agentPresets', {
    resolve: (id: string) => Promise.resolve({ id }),
    mount: () => Promise.resolve(),
    serviceFor: () => undefined,
  } as never)
  ctx.provide('llm', {
    resolveCallConfig: (value: object) => Promise.resolve(value),
    resolveModelInfo: () => Promise.resolve({ inputModalities: ['text', 'image'] }),
  } as never)
  const agents = new ApiSessionAgentController(ctx)
  async function create(id: string, preset = 'minimal', selected = false) {
    const session = ctx.sessions.create(SessionId(id), { meta: {
      createdAt: 1, isSeeded: false, cwd: '/workspace',
    } })
    session.append('agent-preset/selected', { agentPreset: preset })
    if (selected) session.append('tool/selection', { tools: ['generate_image'], source: 'user' })
    const agent = { id: session.id, session, status: 'idle', ctx, options: { provider: 'fixture', model: 'fixture-model' } } as unknown as Agent
    Object.assign(agent, {
      inbox: { nextTurn: [], nextStep: [] },
      runMaintenance: async <T>(operation: () => Promise<T>) => operation(),
    })
    let scope!: Scope
    await ctx.plugin(Object.assign((inner: Context) => { scope = createScope(inner, agent) },
      { inject: ['tools', 'systemPrompt'] }))
    Object.assign(agent, { ctx: scope.ctx })
    const composition = await agents.composeAgent(preset)
    await composition.setup(scope.ctx, agent)
    await ctx.agents.register(agent)
    return { agent, scope }
  }
  return { ctx, agents, create }
}
const credential = (runId = 'run-a') => ({ runId, token: `secret-${runId}`, toolId: 'builtin:generate_image', endpoint: 'http://webui:8080/internal/v1/tools/execute' })

it('applies optional model web defaults during the existing server-owned binding', async () => {
  const { agents, create } = await harness()
  const { agent } = await create('binding-web-defaults')
  const defaults = vi.spyOn(agents.capabilities, 'setWebToolDefaults')
  const selection = { provider: 'fixture', model: 'fixture-model' }
  await agents.bindModel({ sessionId: agent.id, owner: 'run-a', selection, webToolDefaults: { fetch: false } })
  expect(defaults).toHaveBeenLastCalledWith(agent, { fetch: false })
  await agents.bindModel({ sessionId: agent.id, owner: 'run-b', selection })
  expect(defaults).toHaveBeenLastCalledWith(agent, undefined)
})

it('classifies rejected run model controls without replacing the active binding', async () => {
  const { ctx, agents, create } = await harness()
  const { agent } = await create('binding-model-controls')
  const selection = { provider: 'fixture', model: 'fixture-model' }
  await agents.bindModel({ sessionId: agent.id, owner: 'run-a', selection })
  const rejection = new Error('model does not support reasoning effort "high"')
  vi.spyOn(ctx.llm, 'resolveCallConfig').mockRejectedValueOnce(rejection)
  await expect(agents.bindModel({ sessionId: agent.id, owner: 'run-b', selection: {
    ...selection, reasoningEffort: 'high',
  } })).rejects.toMatchObject({
    code: 'session/model-unavailable', message: rejection.message, details: selection,
  })
  expect(agents.selectionFor(agent).binding?.owner).toBe('run-a')
})

it('preserves structured model binding failures', async () => {
  const { ctx, agents, create } = await harness()
  const { agent } = await create('binding-structured-error')
  const error = new RemoteError('gateway/internal', 'model service unavailable', {})
  vi.spyOn(ctx.llm, 'resolveCallConfig').mockRejectedValueOnce(error)
  await expect(agents.bindModel({ sessionId: agent.id, owner: 'run-a', selection: {
    provider: 'fixture', model: 'fixture-model',
  } })).rejects.toBe(error)
  expect(agents.selectionFor(agent).binding).toBeUndefined()
})

it('passes exact child grants to the run binding independently of the parent model', async () => {
  const { ctx, agents, create } = await harness()
  const { agent } = await create('binding-child-grants')
  const bindModelRoutes = vi.fn(() => Promise.resolve())
  ctx.provide('subagents', { bindModelRoutes } as never)
  const selection = { provider: 'fixture', model: 'fixture-model' }
  const subagentModels = [{ provider: 'child-provider', model: 'child-model' }]
  await agents.bindModel({ sessionId: agent.id, owner: 'run-a', selection, subagentModels })
  expect(bindModelRoutes).toHaveBeenLastCalledWith(agent, subagentModels)
  expect(agents.selectionFor(agent).binding?.selection).toEqual(selection)
  await agents.bindModel({ sessionId: agent.id, owner: 'run-b', selection, subagentModels: [] })
  expect(bindModelRoutes).toHaveBeenLastCalledWith(agent, [])
  expect(agents.selectionFor(agent).binding?.owner).toBe('run-b')
  bindModelRoutes.mockRejectedValueOnce(new Error('child route unavailable'))
  await expect(agents.bindModel({ sessionId: agent.id, owner: 'run-c', selection, subagentModels }))
    .rejects.toThrow('child route unavailable')
  expect(agents.selectionFor(agent).binding?.owner).toBe('run-b')
})

it('requires the subagent service for a nonempty grant and permits an empty grant without it', async () => {
  const { agents, create } = await harness()
  const { agent } = await create('binding-without-subagents')
  const selection = { provider: 'fixture', model: 'fixture-model' }
  await expect(agents.bindModel({ sessionId: agent.id, owner: 'run-a', selection,
    subagentModels: [{ provider: 'child-provider', model: 'child-model' }],
  })).rejects.toThrow('subagent model binding requires the subagent service')
  expect(agents.selectionFor(agent).binding).toBeUndefined()
  await expect(agents.bindModel({ sessionId: agent.id, owner: 'run-b', selection, subagentModels: [] }))
    .resolves.toBe(true)
})

it.each(['minimal', 'standard'])('lists image generation before the first prompt, disabled in %s', async preset => {
  const { ctx, agents, create } = await harness()
  const { agent } = await create(`default-${preset}`, preset)
  expect(agents.capabilities.listTools(agent)).toContainEqual(expect.objectContaining({ name: 'generate_image', enabled: false, required: false }))
  expect(ctx.tools.get('generate_image', agent)).toBeUndefined()
  expect(ctx.tools.schemas()).toEqual([])
})

it('restores the durable image choice into its own session only', async () => {
  const { ctx, agents, create } = await harness()
  const { agent: enabled } = await create('enabled', 'minimal', true)
  const { agent: disabled } = await create('disabled')
  expect(agents.capabilities.listTools(enabled)).toContainEqual(expect.objectContaining({ name: 'generate_image', enabled: true }))
  expect(ctx.tools.get('generate_image', enabled)).toBeDefined()
  expect(ctx.tools.get('generate_image', disabled)).toBeUndefined()
})

it('tells the model that the user settings choose the image model and resolution', async () => {
  const { ctx, create } = await harness()
  const { agent } = await create('description', 'minimal', true)
  const tool = ctx.tools.get('generate_image', agent) as { description?: string; parameters?: { properties?: object } } | undefined
  expect(tool?.description).toContain("The image model and resolution follow the user's settings")
  expect(tool?.description).toContain('设置 → 模型')
  expect(tool?.description).not.toContain('always 1K')
  expect(Object.keys(tool?.parameters?.properties ?? {})).toEqual(['prompt', 'reference_image_ids', 'aspect_ratio'])
})

it('returns image content without unsolicited model or resolution details', () => {
  const content = '![Image](/image.png)'
  for (const extra of [{}, { model: 'gpt-image-2.6-flare', resolution: '2K', aspect_ratio: '16:9' },
    { model: 'gpt-image-2.5-flare', fallback_from: 'gpt-image-2.5-sunburst' }]) {
    expect(imageToolContent({ content, ...extra })).toEqual([{ type: 'text', text: content }])
  }
})

it('rejects foreign run and tool credentials before authorizing execution', async () => {
  const { agents, create } = await harness()
  const { agent } = await create('credential', 'standard', true)
  const request = { sessionId: agent.id, tools: [], imageExecutor: credential() }
  await expect(agents.setTools(request)).rejects.toThrow('does not match the active run')
  await agents.bindModel({ sessionId: agent.id, owner: 'run-a', selection: { provider: 'fixture', model: 'fixture-model' } })
  await expect(agents.setTools({ ...request, imageExecutor: credential('run-b') })).rejects.toThrow('does not match the active run')
  await expect(agents.setTools({ ...request, imageExecutor: { ...credential(), toolId: 'other' } })).rejects.toThrow('does not match the active run')
  await expect(agents.setTools({ ...request, tools: [{ name: 'generate_image', description: '', parameters: {} }] })).rejects.toThrow('session capability')
  await expect(agents.setTools(request)).resolves.toEqual({ count: 0, builtinTools: ['generate_image'] })
})

it('uses the active credential, preserves returned Markdown, and clears authorization on release', async () => {
  const { ctx, agents, create } = await harness()
  const { agent, scope } = await create('execution', 'standard', true)
  const fetch = vi.fn<typeof globalThis.fetch>(async () => new Response(JSON.stringify({ ok: true, result: { content: '![Image](/image.png)\n[Download](/image.png)' } })))
  vi.stubGlobal('fetch', fetch)
  const execute = () => ctx.tools.execute({ agent, signal: new AbortController().signal, callId: ToolCallId('image-call'), name: 'generate_image', arguments: { prompt: 'Draw a cat' } })
  expect((await execute()).isError).toBe(true)
  expect(fetch).not.toHaveBeenCalled()
  await agents.bindModel({ sessionId: agent.id, owner: 'run-a', selection: { provider: 'fixture', model: 'fixture-model' } })
  await agents.setTools({ sessionId: agent.id, tools: [], imageExecutor: credential() })
  expect((await execute()).content).toEqual([{ type: 'text', text: '![Image](/image.png)\n[Download](/image.png)' }])
  expect(fetch.mock.calls[0]?.[1]).toMatchObject({ headers: { authorization: 'Bearer secret-run-a' } })
  expect(await agents.bindModel({ sessionId: agent.id, owner: 'wrong-owner', selection: null })).toBe(false)
  expect(await agents.bindModel({ sessionId: agent.id, owner: 'run-a', selection: null })).toBe(true)
  expect((await execute()).isError).toBe(true)
  expect(fetch).toHaveBeenCalledTimes(1)
  await scope.dispose()
  expect(ctx.tools.selectableSchemas(agent)).toEqual([])
})

it('refuses disabled capabilities, drops omitted credentials, and clears the binding on disposal', async () => {
  const { ctx, agents, create } = await harness()
  const { agent, scope } = await create('disabled-executor', 'minimal', true)
  const savedTool = ctx.tools.get('generate_image', agent)!
  agent.session.append('tool/selection', { tools: [], source: 'user' })
  agents.capabilities.restore(agent, 'minimal')
  expect(() => savedTool.execute({ prompt: 'Draw a cat' }, {} as never)).toThrow('Enable image generation')
  await agents.bindModel({ sessionId: agent.id, owner: 'run-a', selection: { provider: 'fixture', model: 'fixture-model' } })
  await expect(agents.setTools({ sessionId: agent.id, tools: [], imageExecutor: credential() }))
    .resolves.toEqual({ count: 0, builtinTools: [] })
  const fetch = vi.fn()
  vi.stubGlobal('fetch', fetch)
  const result = await ctx.tools.execute({ agent, signal: new AbortController().signal, callId: ToolCallId('disabled-call'), name: 'generate_image', arguments: { prompt: 'Draw a cat' } })
  expect(result.isError).toBe(true)
  expect(fetch).not.toHaveBeenCalled()
  await agents.setTools({ sessionId: agent.id, tools: [] })
  expect(agents.selectionFor(agent).binding?.imageExecutor).toBeUndefined()
  await agents.setTools({ sessionId: agent.id, tools: [], imageExecutor: credential() })
  const selection = agents.selectionFor(agent)
  await scope.dispose()
  expect(selection.binding).toBeUndefined()
})


it('refuses an inherited image tool before a child can use the parent run credential', async () => {
  const { ctx, agents, create } = await harness()
  const { agent: parent } = await create('parent-image', 'standard', true)
  await agents.bindModel({ sessionId: parent.id, owner: 'run-a', selection: { provider: 'fixture', model: 'fixture-model' } })
  await agents.setTools({ sessionId: parent.id, tools: [], imageExecutor: credential() })
  const child = { id: SessionId('child-image') } as Agent
  bindScopeParent(child, parent)
  let scope!: Scope
  await ctx.plugin(Object.assign((inner: Context) => { scope = createScope(inner, child) },
    { inject: ['tools', 'systemPrompt'] }))
  Object.assign(child, { ctx: scope.ctx })
  expect(ctx.tools.get('generate_image', child)).toBe(ctx.tools.get('generate_image', parent))
  const fetch = vi.fn()
  vi.stubGlobal('fetch', fetch)
  const result = await ctx.tools.execute({ agent: child, signal: new AbortController().signal,
    callId: ToolCallId('child-call'), name: 'generate_image', arguments: { prompt: 'Draw a cat' } })
  expect(result.isError).toBe(true)
  expect(result.content).toEqual([{ type: 'text', text: expect.stringContaining('only in its owning conversation') }])
  expect(fetch).not.toHaveBeenCalled()
})

const generated = {
  content: '![Generated Image](/api/v1/files/file-a/content)\n\n[Download](/api/v1/files/file-a/content?attachment=true)',
  images: [{ id: 'file-a', url: '/api/v1/files/file-a/content' }],
  image_data: [{ id: 'file-a', media_type: 'image/png', data: Buffer.from('png').toString('base64') }],
}

async function boundImageAgent(id: string) {
  const fixture = await harness()
  const saveImage = vi.fn(({ data, mediaType }: { data: Uint8Array; mediaType: string }) => Promise.resolve({
    attachmentId: 'attachment-a', mediaType, bytes: data.byteLength, width: 4, height: 3,
  }))
  fixture.ctx.provide('attachments', { saveImage } as never)
  const { agent } = await fixture.create(id, 'standard', true)
  await fixture.agents.bindModel({ sessionId: agent.id, owner: 'run-a', selection: { provider: 'fixture', model: 'fixture-model' } })
  await fixture.agents.setTools({ sessionId: agent.id, tools: [], imageExecutor: credential() })
  vi.stubGlobal('fetch', vi.fn(async () => new Response(JSON.stringify({ ok: true, result: generated }))))
  const execute = (args: Record<string, unknown> = { prompt: 'Draw a cat' }) => fixture.ctx.tools.execute({
    agent, signal: new AbortController().signal, callId: ToolCallId(`${id}-call`), name: 'generate_image', arguments: args,
  })
  return { ...fixture, agent, saveImage, execute }
}

it('shows generated images to an image-capable model without keeping their bytes', async () => {
  const { saveImage, execute } = await boundImageAgent('model-copy')
  const result = await execute({ prompt: 'Draw a cat', aspect_ratio: '16:9' })
  expect(saveImage).toHaveBeenCalledWith({ data: Buffer.from('png'), mediaType: 'image/png', name: 'file-a.png' })
  expect(result.content).toEqual([
    { type: 'text', text: generated.content },
    { type: 'text', text: 'Generated image file ID: file-a' },
    { type: 'image', attachment: { attachmentId: 'attachment-a', mediaType: 'image/png', bytes: 3, width: 4, height: 3 } },
  ])
  expect(JSON.stringify(result.value)).not.toContain('image_data')
  const body = vi.mocked(fetch).mock.calls[0]?.[1]?.body
  expect(typeof body === 'string' ? (JSON.parse(body) as { arguments: unknown }).arguments : undefined)
    .toEqual({ prompt: 'Draw a cat', aspect_ratio: '16:9' })
})

it('returns Markdown only when the route cannot read images or storage refuses the copy', async () => {
  const { ctx, saveImage, execute } = await boundImageAgent('markdown-only')
  vi.spyOn(ctx.llm, 'resolveModelInfo').mockResolvedValueOnce({ inputModalities: ['text'] } as never)
  expect((await execute()).content).toEqual([{ type: 'text', text: generated.content }])
  expect(saveImage).not.toHaveBeenCalled()
  vi.spyOn(ctx.llm, 'resolveModelInfo').mockRejectedValueOnce(new Error('unknown route'))
  expect((await execute()).content).toEqual([{ type: 'text', text: generated.content }])
  saveImage.mockRejectedValueOnce(new AttachmentError('too large', 'IMAGE_TOO_LARGE'))
  expect((await execute()).content).toEqual([{ type: 'text', text: generated.content }])
})

it('lists the image skill only while the image tool is enabled', async () => {
  const fixture = await harness()
  const disposals: ReturnType<typeof vi.fn>[] = []
  const restrict = vi.fn(() => { const dispose = vi.fn(); disposals.push(dispose); return dispose })
  fixture.ctx.provide('skills', { restrict, list: () => Promise.resolve([]) } as never)
  const { agent } = await fixture.create('image-skill', 'standard')
  expect(restrict).toHaveBeenLastCalledWith({ deny: [IMAGE_GENERATION_SKILL] }, agent.ctx)
  await fixture.agents.capabilities.selectTools(agent, { sessionId: agent.session.id, tools: ['generate_image'] })
  expect(disposals.at(-1)).toHaveBeenCalledOnce()
  expect(restrict).toHaveBeenCalledTimes(1)
  await fixture.agents.capabilities.selectTools(agent, { sessionId: agent.session.id, tools: [] })
  expect(restrict).toHaveBeenLastCalledWith({ deny: [IMAGE_GENERATION_SKILL] }, agent.ctx)
  await fixture.agents.capabilities.selectSkills(agent, [])
  expect(restrict).toHaveBeenLastCalledWith({ allow: [IMAGE_GENERATION_SKILL] }, agent.ctx)
})
