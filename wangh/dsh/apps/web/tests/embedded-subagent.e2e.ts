import { fileURLToPath } from 'node:url'
import { chromium } from 'playwright'
import { expect, it, onTestFailed, onTestFinished } from 'vitest'
import { createUserMessage, LlmAdapter, ToolCallId, type StreamChunk } from '@deepseek-ai/dsh-llm'
import { SessionId } from '@deepseek-ai/dsh-session'
import { defineTool } from '@deepseek-ai/dsh-tools'
import type {} from '@deepseek-ai/dsh-subagent'
import { launchWebScaffold } from './scaffold.ts'
import { newEnglishPage } from './support.ts'

const PROVIDER = 'embedded-subagent-test'
const PARENT_RESULT = 'PARENT_RESULT'
const CHILD_RESULT = 'CHILD_RESULT'
const CHILD_LABEL = 'Delegated researcher'
const TOOLS = [
  { name: 'embedded_probe', output: 'CHILD_TOOL_OUTPUT' },
  { name: 'embedded_failure', output: 'CHILD_TOOL_FAILURE' },
] as const

function* reply(text: string): Generator<StreamChunk> {
  yield { type: 'block-start', index: 0, blockType: 'text' }
  yield { type: 'text-delta', index: 0, text }
  yield { type: 'block-end', index: 0, block: { type: 'text', text } }
  yield { type: 'finish', reason: { kind: 'stop' } }
}

/** The parent finishes, then the child runs two tools and waits before returning its answer. */
class SubagentTestAdapter extends LlmAdapter {
  readonly finishChild = Promise.withResolvers<void>()
  private calls = 0

  override async *stream(): AsyncIterable<StreamChunk> {
    switch (this.calls++) {
      case 0:
        yield* reply(PARENT_RESULT)
        return
      case 1:
        for (const [index, { name }] of TOOLS.entries()) {
          const id = ToolCallId(`embedded-subagent-tool-${index}`)
          const args = '{}'
          yield { type: 'block-start', index, blockType: 'tool-call' }
          yield { type: 'tool-call-delta', index, id, name, argumentsDelta: args }
          yield { type: 'block-end', index, block: { type: 'tool-call', id, name, arguments: args } }
        }
        yield { type: 'finish', reason: { kind: 'tool-calls' } }
        return
      default:
        await this.finishChild.promise
        yield* reply(CHILD_RESULT)
    }
  }
}

it.each([
  { width: 1440, colorScheme: 'light' },
  { width: 320, colorScheme: 'dark' },
] as const)('opens the running subagent trajectory and returns to the embedded parent at $width px in $colorScheme mode', async ({ width, colorScheme }) => {
  const scaffold = await launchWebScaffold({
    extraOverlayPath: fileURLToPath(new URL('./embedded-subagent.overlay.yml', import.meta.url)),
  })
  const adapter = new SubagentTestAdapter()
  const browser = await chromium.launch()
  onTestFinished(async () => {
    adapter.finishChild.resolve()
    await browser.close()
    await scaffold.close()
  })
  scaffold.ctx.effect(() => scaffold.ctx.llm.registerAdapter([PROVIDER], adapter), 'embedded subagent test adapter')
  const [probe, failure] = TOOLS
  scaffold.ctx.effect(() => scaffold.ctx.tools.register(defineTool({
    name: probe.name, description: 'Return the subagent fixture result.', parameters: {},
    output: { schema: { type: 'string' }, render: (_args, result) => [{ type: 'text', text: result }] },
    execute: async () => probe.output,
  })))
  scaffold.ctx.effect(() => scaffold.ctx.tools.register(defineTool({
    name: failure.name, description: 'Report the subagent fixture error.', parameters: {},
    output: { schema: { type: 'null' }, render: () => [] },
    execute: async () => { throw new Error(failure.output) },
  })))
  const id = SessionId('embedded-subagent-parent')
  const parent = await scaffold.ctx.agents.create({
    sessionId: id, meta: { cwd: scaffold.workspaceCwd, agentPreset: 'standard' },
    agentOptions: { provider: PROVIDER, model: 'test' },
  })
  parent.agent.session.append('tool/selection', { tools: ['subagent'], source: 'user', subagentsEnabled: true })
  parent.agent.followup(createUserMessage({ content: [{ type: 'text', text: 'Delegate research.' }], source: { kind: 'user' } }))
  await parent.agent.whenIdle()
  expect(parent.agent.session.snapshotEvents()).toEqual(expect.arrayContaining([
    expect.objectContaining({ type: 'assistant/message', data: expect.objectContaining({ message:
      expect.objectContaining({ content: expect.arrayContaining([{ type: 'text', text: PARENT_RESULT }]) }),
    }) }),
  ]))
  const page = await newEnglishPage(browser)
  await page.setViewportSize({ width, height: 844 })
  await page.emulateMedia({ colorScheme })
  const timeline: string[] = []
  let follows = 0
  let sockets = 0
  let projectionReads = 0
  page.on('request', request => {
    if (new URL(request.url()).pathname === '/api/session/projections') projectionReads += 1
  })
  page.on('websocket', socket => {
    sockets += 1
    socket.on('framesent', ({ payload }) => {
      if (typeof payload !== 'string') return
      const sent = JSON.parse(payload) as { type: string; endpoint?: string }
      if (sent.type === 'open' && sent.endpoint === 'session/follow') follows += 1
    })
  })
  page.on('pageerror', error => { timeline.push(error.message) })
  onTestFailed(() => { console.error(timeline) })
  await page.addInitScript(({ id, cwd }) => {
    if (window === window.parent) return
    Object.assign(window, { __DSH_EMBEDDED__: true, __DSH_BASE_PATH__: '/', __DSH_SESSION_ID__: id,
      __DSH_SESSION_BLANK__: false, __DSH_WORKSPACE_ROOT__: cwd,
      __WANGH_WORKSPACE__: { sessionId: id, root: cwd, chatId: id, chatPath: `/c/${id}` },
    })
    document.addEventListener('DOMContentLoaded', () => {
      document.documentElement.style.setProperty('--wangh-host-controls-start-inset', '42px')
      document.documentElement.style.setProperty('--wangh-host-controls-inset', '120px')
    }, { once: true })
  }, { id, cwd: scaffold.workspaceCwd })
  await page.goto(scaffold.authenticatedUrl)
  const host = new URL('/__embedded-subagent', scaffold.baseUrl).href
  await page.route(host, route => route.fulfill({ contentType: 'text/html', body:
    '<style>body { margin: 0 }iframe { border: 0; width: 100%; height: 100vh }</style><iframe src="/"></iframe>' }))
  await page.goto(host)
  const frame = page.frameLocator('iframe')
  const parentResult = frame.getByText(PARENT_RESULT, { exact: true })
  await parentResult.waitFor({ timeout: 30_000 })
  await expect.poll(() => frame.locator('body').getAttribute('data-ds-dark-theme')).toBe(colorScheme === 'dark' ? '' : null)
  const input = frame.locator('[data-composer-input][contenteditable="true"]').last()
  await input.fill('Parent draft')

  const rootProjectionReads = projectionReads
  const child = await scaffold.ctx.subagents.startActivation({
    delivery: 'caller', provider: 'spawn', label: CHILD_LABEL, signal: new AbortController().signal,
    prompt: [{ type: 'text', text: 'Check the source.' }], parent: parent.agent,
    agentOptions: { provider: PROVIDER, model: 'test' },
  })
  await expect.poll(() => scaffold.ctx.agents.get(child.childId)?.status).toBe('running')
  const tree = frame.getByRole('tree', { name: 'Subagent sessions' })
  await frame.getByRole('button', { name: '1 subagent running', exact: true }).click()
  expect(projectionReads).toBe(rootProjectionReads)
  const beforeOpen = { follows, sockets, projectionReads, time: performance.now() }
  await tree.getByRole('treeitem', { name: new RegExp(CHILD_LABEL) }).click()
  const hierarchy = frame.getByRole('navigation', { name: 'Session hierarchy' })
  await hierarchy.getByRole('button', { name: `Switch subagent: ${CHILD_LABEL}` }).waitFor()
  await frame.getByRole('button', { name: /Task message received/ }).click()
  await frame.getByText(/Check the source/).first().waitFor()
  expect(follows - beforeOpen.follows).toBe(1)
  expect(sockets).toBe(beforeOpen.sockets)
  expect(projectionReads).toBe(beforeOpen.projectionReads)
  console.info(`Running child first screen: ${Math.round(performance.now() - beforeOpen.time)} ms`)
  const tab = frame.getByRole('tab', { name: 'Trajectory', exact: true })
  if (await tab.isVisible()) {
    await tab.click()
  } else {
    await frame.getByRole('button', { name: 'More conversation views', exact: true }).click()
    await frame.getByRole('menuitem', { name: 'Trajectory', exact: true }).click()
  }
  for (const { name, output } of TOOLS) {
    await frame.locator('tr[data-kind="tool"]').filter({ hasText: name }).click()
    const details = frame.getByRole('complementary', { name: 'Event details' })
    await details.getByRole('tab', { name: 'Result', exact: true }).click()
    await expect.poll(() => details.getByRole('tabpanel').textContent(), { timeout: 6000 }).toContain(output)
    await details.getByRole('button', { name: 'Close details' }).click()
  }

  adapter.finishChild.resolve()
  await frame.getByRole('tab', { name: 'Chat', exact: true }).click()
  await frame.getByText(CHILD_RESULT, { exact: true }).waitFor()
  const back = hierarchy.getByRole('button', { name: 'Back', exact: true })
  await back.click()
  await parentResult.waitFor()
  await expect.poll(() => input.textContent()).toBe('Parent draft')
  await frame.getByRole('button', { name: '1 subagent', exact: true }).click()
  const finishedOpen = { follows, sockets, projectionReads, time: performance.now() }
  await tree.getByRole('treeitem', { name: new RegExp(`${CHILD_LABEL}.*completed`) }).click()
  await frame.getByText(CHILD_RESULT, { exact: true }).waitFor()
  expect(follows - finishedOpen.follows).toBeLessThanOrEqual(1)
  expect(sockets).toBe(finishedOpen.sockets)
  expect(projectionReads).toBe(finishedOpen.projectionReads)
  console.info(`Completed child first screen: ${Math.round(performance.now() - finishedOpen.time)} ms`)
  await back.click()
  await parentResult.waitFor()
}, 60_000)
