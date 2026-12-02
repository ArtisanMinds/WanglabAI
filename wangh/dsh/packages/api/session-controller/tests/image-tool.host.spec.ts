import { Context } from '@deepseek-ai/cordis'
import { mountAgentLoopTestDependencies, mountAgentLoopTestHarness } from '@deepseek-ai/dsh-agent-loop-testkit'
import { executeModelToolFixture } from '@deepseek-ai/dsh-tool-testkit'
import { agentPresetProjectionDefinition } from '@deepseek-ai/dsh-agent-preset-registry'
import { SessionId } from '@deepseek-ai/dsh-session'
import { bindScopeParent } from '@deepseek-ai/dsh-scope'
import { ToolCallId } from '@deepseek-ai/dsh-llm'
import { AttachmentError } from '@deepseek-ai/dsh-attachment'
import TypertRegistry from '@deepseek-ai/dsh-typert-registry'
import { RemoteError } from '@deepseek-ai/dsh-typert-protocol'
import { afterEach, expect, it, vi } from 'vitest'
import { ApiSessionAgentController } from '../src/agent.ts'
import { IMAGE_GENERATION_SKILL, imageToolContent } from '../src/image-tool.ts'
import { installSessionReadTestServices } from './test-remote.ts'
import { MockAdapter } from '../../../core/agent-loop/tests/mock-adapter.ts'

const roots: Context[] = []
afterEach(async () => {
  vi.unstubAllGlobals()
  await Promise.all(roots.splice(0).map(ctx => ctx.fiber.dispose()))
})

async function harness() {
  const ctx = new Context()
  roots.push(ctx)
  await ctx.plugin(TypertRegistry)
  await mountAgentLoopTestDependencies(ctx)
  installSessionReadTestServices(ctx)
  const presetProjection = await ctx.sessionProjections.register(agentPresetProjectionDefinition)
  ctx.provide('agentDefaultModel', {
    currentSelection: () => ({ provider: 'fixture', model: 'fixture-model' }),
    saveSelection: () => Promise.resolve(),
  } as never)
  ctx.provide('agentPresets', {
    resolve: (id: string) => Promise.resolve({ id }),
    mount: () => Promise.resolve(),
    serviceFor: () => undefined,
    presetForSession: (session: Parameters<typeof presetProjection.stateOf>[0]) => presetProjection.stateOf(session) ?? undefined,
  } as never)
  const adapter = new MockAdapter([])
  vi.spyOn(adapter, 'resolveModel').mockImplementation(async (provider, model) => ({
    provider, id: model, name: model, inputModalities: ['text', 'image'],
  }))
  ctx.llm.registerAdapter(['fixture'], adapter)
  await mountAgentLoopTestHarness(ctx)
  const agents = new ApiSessionAgentController(ctx)
  await agents.initialize()
  async function create(id: string, preset = 'minimal', selected = false) {
    const composition = await agents.composeAgent(preset)
    const handle = await ctx.agents.create({
      sessionId: SessionId(id),
      agentOptions: { provider: 'fixture', model: 'fixture-model' },
      meta: { cwd: '/workspace' },
      setup: async (agentCtx, agent) => {
        agent.session.append('agent-preset/selected', { agentPreset: preset })
        if (selected) agent.session.append('tool/selection', { tools: ['generate_image'], source: 'user' })
        return composition.setup(agentCtx, agent)
      },
    })
    return { agent: handle.agent, scope: { dispose: () => handle.dispose() } }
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
  expect(agent.model.current()).toEqual(selection)
  expect(await agents.bindModel({ sessionId: agent.id, owner: 'run-b', selection: null })).toBe(false)
  expect(await agents.bindModel({ sessionId: agent.id, owner: 'run-a', selection: null })).toBe(true)
})

it('preserves structured model binding failures', async () => {
  const { ctx, agents, create } = await harness()
  const { agent } = await create('binding-structured-error')
  const error = new RemoteError('gateway/internal', 'model service unavailable', {})
  vi.spyOn(ctx.llm, 'resolveCallConfig').mockRejectedValueOnce(error)
  await expect(agents.bindModel({ sessionId: agent.id, owner: 'run-a', selection: {
    provider: 'fixture', model: 'fixture-model',
  } })).rejects.toBe(error)
  expect(agent.model.current()).toEqual({ provider: 'fixture', model: 'fixture-model' })
  expect(await agents.bindModel({ sessionId: agent.id, owner: 'run-a', selection: null })).toBe(false)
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
  expect(agent.model.current()).toEqual(selection)
  await agents.bindModel({ sessionId: agent.id, owner: 'run-b', selection, subagentModels: [] })
  expect(bindModelRoutes).toHaveBeenLastCalledWith(agent, [])
  expect(await agents.bindModel({ sessionId: agent.id, owner: 'run-a', selection: null })).toBe(false)
  bindModelRoutes.mockRejectedValueOnce(new Error('child route unavailable'))
  await expect(agents.bindModel({ sessionId: agent.id, owner: 'run-c', selection, subagentModels }))
    .rejects.toThrow('child route unavailable')
  expect(await agents.bindModel({ sessionId: agent.id, owner: 'run-c', selection: null })).toBe(false)
  expect(await agents.bindModel({ sessionId: agent.id, owner: 'run-b', selection: null })).toBe(true)
})

it('requires the subagent service for a nonempty grant and permits an empty grant without it', async () => {
  const { agents, create } = await harness()
  const { agent } = await create('binding-without-subagents')
  const selection = { provider: 'fixture', model: 'fixture-model' }
  await expect(agents.bindModel({ sessionId: agent.id, owner: 'run-a', selection,
    subagentModels: [{ provider: 'child-provider', model: 'child-model' }],
  })).rejects.toThrow('subagent model binding requires the subagent service')
  expect(await agents.bindModel({ sessionId: agent.id, owner: 'run-a', selection: null })).toBe(false)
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
  const execute = () => executeModelToolFixture(ctx, { agent, signal: new AbortController().signal, callId: ToolCallId('image-call'), name: 'generate_image', arguments: { prompt: 'Draw a cat' } })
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

it('installs surface instructions with the run tools and replaces them on the next call', async () => {
  const { agents, create } = await harness()
  const { agent, scope } = await create('surface-instructions')
  const promptText = async () => (await agent.ctx.systemPrompt.assemble({ agent, scope: agent })).sections.map(section => section.text).join('\n')
  await agents.setTools({ sessionId: agent.id, tools: [], instructions: 'Answer from the selected paper.' })
  expect(await promptText()).toContain('Answer from the selected paper.')
  await agents.setTools({ sessionId: agent.id, tools: [] })
  expect(await promptText()).not.toContain('Answer from the selected paper.')
  await scope.dispose()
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
  const execute = () => executeModelToolFixture(ctx, { agent, signal: new AbortController().signal, callId: ToolCallId('disabled-call'), name: 'generate_image', arguments: { prompt: 'Draw a cat' } })
  const result = await execute()
  expect(result.isError).toBe(true)
  expect(fetch).not.toHaveBeenCalled()
  await agents.setTools({ sessionId: agent.id, tools: [] })
  await agents.capabilities.selectTools(agent, { sessionId: agent.id, tools: ['generate_image'] })
  expect((await execute()).isError).toBe(true)
  expect(fetch).not.toHaveBeenCalled()
  await agents.setTools({ sessionId: agent.id, tools: [], imageExecutor: credential() })
  await scope.dispose()
  expect(await agents.bindModel({ sessionId: agent.id, owner: 'run-a', selection: null })).toBe(false)
  expect((await execute()).isError).toBe(true)
  expect(fetch).not.toHaveBeenCalled()
})


it('refuses an inherited image tool before a child can use the parent run credential', async () => {
  const { ctx, agents, create } = await harness()
  const { agent: parent } = await create('parent-image', 'standard', true)
  await agents.bindModel({ sessionId: parent.id, owner: 'run-a', selection: { provider: 'fixture', model: 'fixture-model' } })
  await agents.setTools({ sessionId: parent.id, tools: [], imageExecutor: credential() })
  const { agent: child } = await ctx.agents.create({
    sessionId: SessionId('child-image'), parentAgent: parent, agentOptions: parent.options,
    setup: (_agentCtx, child) => { bindScopeParent(child, parent) },
  })
  expect(ctx.tools.get('generate_image', child)).toBe(ctx.tools.get('generate_image', parent))
  const fetch = vi.fn()
  vi.stubGlobal('fetch', fetch)
  const result = await executeModelToolFixture(ctx, { agent: child, signal: new AbortController().signal,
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
  const execute = (args: Record<string, unknown> = { prompt: 'Draw a cat' }) => executeModelToolFixture(fixture.ctx, {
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

it.each(['writing_read', 'library_paper'])('shows existing project images through %s without losing text metadata', async (name) => {
  const { ctx, agent, agents, saveImage } = await boundImageAgent(`read-${name}`)
  await agents.setTools({ sessionId: agent.id, tools: [{ name, description: 'Read saved content',
    parameters: { type: 'object', properties: {} }, executor: { ...credential(), toolId: `builtin:${name}` } }] })
  const execute = () => executeModelToolFixture(ctx, { agent, signal: new AbortController().signal,
    callId: ToolCallId(`call-${name}`), name, arguments: {} })
  const source = { path: 'figures/result.png', revision: 3,
    image_data: [{ id: 'figures/result.png', media_type: 'image/png', data: Buffer.from('png').toString('base64') }] }
  vi.mocked(fetch).mockResolvedValue(new Response(JSON.stringify({ ok: true, result: source })))
  const result = await execute()
  expect(result.isError).toBe(false)
  expect(result.content).toContainEqual({ type: 'image', attachment: {
    attachmentId: 'attachment-a', mediaType: 'image/png', bytes: 3, width: 4, height: 3 } })
  expect(JSON.stringify(result.value)).not.toContain('image_data')
  expect(result.value).toMatchObject({ path: source.path, revision: 3 })
  expect(saveImage).toHaveBeenCalledOnce()
  const text = { path: 'main.tex', revision: 4, content: '1\tRequested edit', total_lines: 1 }
  vi.mocked(fetch).mockResolvedValue(new Response(JSON.stringify({ ok: true, result: text })))
  expect((await execute()).content).toEqual([{ type: 'text', text: JSON.stringify(text) }])
  vi.mocked(fetch).mockResolvedValue(new Response(JSON.stringify({ ok: true, result: source })))
  vi.spyOn(ctx.llm, 'resolveModelInfo').mockResolvedValueOnce({ inputModalities: ['text'] } as never)
  const unsupported = await execute()
  expect(unsupported.isError).toBe(true)
  expect(unsupported.content).toEqual([{ type: 'text', text: expect.stringContaining('cannot view this image') }])
})

it('gates each bundled tool skill on its matching enabled tool', async () => {
  const fixture = await harness()
  const disposals: ReturnType<typeof vi.fn>[] = []
  const restrict = vi.fn((..._args: unknown[]) => { const dispose = vi.fn(); disposals.push(dispose); return dispose })
  fixture.ctx.provide('skills', { restrict, list: () => Promise.resolve([]) } as never)
  const { agent } = await fixture.create('image-skill', 'standard')
  expect(restrict).toHaveBeenLastCalledWith({ deny: [IMAGE_GENERATION_SKILL, 'professional-search'] }, agent.ctx)
  await fixture.agents.capabilities.selectTools(agent, { sessionId: agent.session.id, tools: ['generate_image'] })
  expect(disposals[0]).toHaveBeenCalledOnce()
  expect(restrict.mock.calls.at(-1)?.[0]).toEqual({ deny: ['professional-search'] })
  expect(restrict).toHaveBeenCalledTimes(2)
  await fixture.agents.capabilities.selectTools(agent, { sessionId: agent.session.id, tools: [] })
  expect(restrict).toHaveBeenLastCalledWith({ deny: [IMAGE_GENERATION_SKILL, 'professional-search'] }, agent.ctx)
  await fixture.agents.capabilities.selectTools(agent, { sessionId: agent.session.id, tools: ['web_research'] })
  expect(restrict).toHaveBeenLastCalledWith({ deny: [IMAGE_GENERATION_SKILL] }, agent.ctx)
  await fixture.agents.capabilities.selectSkills(agent, [])
  expect(restrict).toHaveBeenLastCalledWith({ allow: [IMAGE_GENERATION_SKILL, 'professional-search'] }, agent.ctx)
})


it.each(['minimal', 'standard'])('keeps run-owned Library tools enabled without a user toggle in %s', async preset => {
  const { ctx, agents, create } = await harness()
  const { agent } = await create(`library-${preset}`, preset, true)
  await agents.bindModel({ sessionId: agent.id, owner: 'run-a', selection: { provider: 'fixture', model: 'fixture-model' } })
  const names = ['library_search', 'library_paper', 'library_update_paper', 'library_graph']
  await agents.setTools({ sessionId: agent.id, tools: names.map(name => ({
    name, description: `Library tool ${name}`, parameters: { type: 'object' },
    executor: { ...credential(), toolId: `builtin:${name}` },
  })) })
  for (const name of names) {
    expect(ctx.tools.get(name, agent)).toBeDefined()
    expect(agents.capabilities.listTools(agent)).toContainEqual(expect.objectContaining({ name, enabled: true, required: true }))
  }
  expect(ctx.tools.get('generate_image', agent)).toBeDefined()
  await agents.capabilities.selectTools(agent, { sessionId: agent.id, tools: [] })
  for (const name of names) expect(ctx.tools.get(name, agent)).toBeDefined()
  await agents.setTools({ sessionId: agent.id, tools: [] })
  expect(ctx.tools.get('library_search', agent)).toBeUndefined()
  expect(ctx.tools.get('writing_read', agent)).toBeUndefined()
})

it.each(['minimal', 'standard'])('limits writing file access to the bound project in %s', async preset => {
  const { ctx, agents, create } = await harness()
  const { agent } = await create(`writing-${preset}`, preset, true)
  const { agent: ordinary } = await create(`ordinary-${preset}`, preset)
  const forbidden = ['bash', 'pwsh', 'read', 'write', 'edit', 'glob', 'grep', 'read_image', 'library_search', 'subagent']
  const executed = vi.fn()
  for (const name of forbidden) ctx.tools.register({ name, description: name, parameters: { type: 'object' },
    output: { schema: { type: 'null' }, render: () => [] }, execute: executed })
  agents.capabilities.restore(ordinary, preset)
  expect(ctx.tools.get('read', ordinary)).toBeDefined()
  await agents.bindModel({ sessionId: agent.id, owner: 'run-a', selection: { provider: 'fixture', model: 'fixture-model' } })
  const names = ['writing_files', 'writing_read', 'writing_edit']
  await agents.setTools({ sessionId: agent.id, tools: names.map(name => ({
    name, description: name, parameters: { type: 'object' },
    executor: { ...credential(), toolId: `builtin:${name}` },
  })) })
  await agents.capabilities.selectTools(agent, { sessionId: agent.id, tools: [] })
  for (const name of names) expect(ctx.tools.get(name, agent)).toBeDefined()
  for (const name of forbidden) {
    expect(ctx.tools.get(name, agent)).toBeUndefined()
    await expect(agents.capabilities.selectTools(agent, { sessionId: agent.id, tools: [name] }))
      .rejects.toMatchObject({ code: 'session/tool-not-found' })
    const result = await executeModelToolFixture(ctx, { agent, signal: new AbortController().signal,
      callId: ToolCallId(`blocked-${name}`), name, arguments: { path: 'root.tex' } })
    expect(result.isError).toBe(true)
  }
  expect(executed).not.toHaveBeenCalled()
  expect(ctx.tools.get('read', ordinary)).toBeDefined()
  await agents.setTools({ sessionId: agent.id, tools: [] })
  expect(ctx.tools.get('writing_read', agent)).toBeUndefined()
  expect(ctx.tools.get('read', agent)).toBeDefined()
})
