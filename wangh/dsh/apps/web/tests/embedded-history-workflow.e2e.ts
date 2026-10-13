/** Same-origin embedding fixture over the real DSH persistence and browser transport. */
import { readFile } from 'node:fs/promises'
import yaml from 'js-yaml'
import { entryListSchema } from '@deepseek-ai/cordis-plugin-include'
import { SessionId } from '@deepseek-ai/dsh-session'
import { chromium } from 'playwright'
import { expect, it } from 'vitest'
import { createChatScrollFixture } from './chat-scroll-fixture.ts'
import { launchWebScaffold, seedSession } from './scaffold.ts'
import { newEnglishPage } from './support.ts'

it('opens cold history, branches, reopens, and switches Chat/Work through a same-origin iframe', async () => {
  const production = yaml.load(await readFile(new URL('../../../../runtime/wanglab.patch.yml', import.meta.url), 'utf8'),
    { schema: entryListSchema }) as Array<{ id: string; config?: { allowIdleSelection?: boolean } }>
  const presetPatch = production.find(row => row.id === 'agent-preset-registry')
  expect(presetPatch?.config?.allowIdleSelection).toBe(true)
  const scaffold = await launchWebScaffold()
  const browser = await chromium.launch()
  const page = await newEnglishPage(browser)
  const diagnostic: string[] = []
  page.on('pageerror', error => diagnostic.push(`pageerror ${error.message}`))
  page.on('console', message => {
    if (['warning', 'error'].includes(message.type())) diagnostic.push(`${message.type()} ${message.text()}`)
  })
  page.on('requestfailed', request => diagnostic.push(`requestfailed ${request.url()} ${request.failure()?.errorText}`))
  page.on('response', response => {
    if (response.url().includes('/api/')) diagnostic.push(`response ${response.status()} ${response.url()}`)
  })
  page.on('websocket', socket => {
    diagnostic.push(`ws open ${socket.url()}`)
    socket.on('close', () => diagnostic.push(`ws close ${socket.url()}`))
    socket.on('socketerror', error => diagnostic.push(`ws error ${String(error)}`))
  })
  try {
    const fixture = createChatScrollFixture({ markerPrefix: 'EMBEDDED_WORKFLOW', title: 'Embedded workflow', turns: 2 })
    const sourceId = await seedSession(scaffold, fixture.log, 'embedded-workflow-source', 'standard')
    const target = { sessionId: sourceId, root: scaffold.workspaceCwd, chatPath: '/c/source', chatId: 'source' }
    await page.addInitScript(() => {
      if (window === window.parent) return
      const current = Reflect.get(window.parent, '__testTarget')
      Object.assign(window, { __DSH_EMBEDDED__: true, __DSH_BASE_PATH__: '/',
        __DSH_SESSION_ID__: current.sessionId, __DSH_WORKSPACE_ROOT__: current.root, __WANGH_WORKSPACE__: current })
      window.addEventListener('message', event => {
        Reflect.set(window, '__testLastMessage', { origin: event.origin, sameParent: event.source === window.parent, data: event.data })
      })
    })
    await page.goto(scaffold.authenticatedUrl, { waitUntil: 'load' })
    const parentUrl = new URL('/__embedded-workflow', scaffold.baseUrl).href
    await page.route(parentUrl, route => route.fulfill({ contentType: 'text/html', body: `<!doctype html>
      <script>
        window.__testTarget = ${JSON.stringify(target)};
        window.__testMessages = [];
        addEventListener('message', event => {
          const frame = document.querySelector('iframe');
          if (event.origin !== location.origin || event.source !== frame.contentWindow) return;
          window.__testMessages.push(event.data);
          if (event.data.type !== 'wangh:dsh:chat-forked') return;
          const sessionId = event.data.chatId;
          window.__testTarget = { ...window.__testTarget, sessionId, chatId: sessionId, chatPath: '/c/' + sessionId };
          frame.contentWindow.postMessage({ type: 'wangh:dsh:chat-rebind', requestId: 'branch-browser-test',
            basePath: '/', sessionId, workspaceRoot: window.__testTarget.root,
            modelId: 'deepseek-v4-flash', workspace: window.__testTarget }, location.origin);
        });
      </script><iframe src="/" style="border:0;width:100%;height:950px"></iframe>` }))
    await page.goto(parentUrl)
    const frame = page.frameLocator('iframe')
    await frame.getByText(fixture.markers.assistant(2), { exact: false }).waitFor({ timeout: 30_000 })
    await expect.poll(() => page.evaluate(() => Reflect.get(window, '__testMessages'))).toEqual(expect.arrayContaining([
      expect.objectContaining({ type: 'wangh:dsh:runtime-state', sessionId: sourceId, ready: true }),
    ]))
    await frame.locator('[data-turn-tail="2"]').getByRole('button', { name: 'Branch into a new conversation', exact: true }).click()
    await expect.poll(() => page.evaluate(() => Reflect.get(window, '__testMessages')), { timeout: 15_000 }).toEqual(expect.arrayContaining([
      expect.objectContaining({ type: 'wangh:dsh:chat-rebound', requestId: 'branch-browser-test' }),
    ]))
    const childId = SessionId(await page.evaluate(() => Reflect.get(window, '__testTarget').sessionId as string))
    expect(childId).not.toBe(sourceId)
    expect(scaffold.ctx.sessions.get(childId)?.header.parentSession).toBe(sourceId)
    await frame.getByText(fixture.markers.assistant(2), { exact: false }).waitFor()
    const childFrame = page.frames().find(candidate => candidate !== page.mainFrame())!
    await childFrame.evaluate(() => location.reload())
    await frame.getByText(fixture.markers.assistant(2), { exact: false }).waitFor({ timeout: 30_000 })
    const selectMode = async (current: string, next: string) => {
      await frame.getByRole('button', { name: current, exact: true }).click()
      const response = page.waitForResponse(value => new URL(value.url()).pathname === '/api/agentPresets/select')
      await frame.getByRole('menuitem').filter({ has: page.getByText(next, { exact: true }) }).click()
      return (await (await response).json()).result
    }
    // The standard Web scaffold deliberately overwrites preset configuration.
    // Check its actual refusal before applying Wanglab's opted-in idle policy.
    expect(await selectMode('Work', 'Chat')).toMatchObject({ ok: false, error: { code: 'agent-preset/locked' } })
    await frame.getByRole('button', { name: 'Work', exact: true }).waitFor()
    scaffold.ctx.agentPresets.config.allowIdleSelection = presetPatch!.config!.allowIdleSelection!
    expect(await selectMode('Work', 'Chat')).toMatchObject({ ok: true, value: 'minimal' })
    await frame.getByRole('button', { name: 'Chat', exact: true }).waitFor()
    expect(await selectMode('Chat', 'Work')).toMatchObject({ ok: true, value: 'standard' })
    await frame.getByRole('button', { name: 'Work', exact: true }).waitFor()
    expect(await frame.getByText(fixture.markers.assistant(2), { exact: false }).isVisible()).toBe(true)
    expect(diagnostic.filter(line => line.startsWith('pageerror '))).toEqual([])
  } catch (error) {
    console.error('EMBEDDED DIAGNOSTIC', diagnostic, await page.locator('iframe').evaluate(element => {
      const host = (element as HTMLIFrameElement).contentWindow!
      return { body: host.document.body.innerText, base: host.document.baseURI,
        target: Reflect.get(host, '__DSH_SESSION_ID__'), lastMessage: Reflect.get(host, '__testLastMessage') }
    }))
    throw error
  } finally {
    try { await browser.close() } finally { await scaffold.close() }
  }
}, 70_000)
