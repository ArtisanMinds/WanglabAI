/** Same-origin embedding fixture over the real DSH persistence and browser transport. */
import { mkdir, readFile, writeFile } from 'node:fs/promises'
import { join } from 'node:path'
import { fileURLToPath } from 'node:url'
import { parseEntryYaml } from '@deepseek-ai/cordis-plugin-include'
import { SessionId } from '@deepseek-ai/dsh-session'
import { chromium } from 'playwright'
import { expect, it } from 'vitest'
import { createChatScrollFixture } from './chat-scroll-fixture.ts'
import { launchWebScaffold, seedSession } from './scaffold.ts'
import { newEnglishPage } from './support.ts'

it('opens cold history, branches, reopens, and switches Chat/Work through a same-origin iframe', async () => {
  const production = parseEntryYaml(await readFile(process.env.DSH_RUNTIME_PATCH_PATH ?? new URL('../../../../runtime/wanglab.patch.yml', import.meta.url), 'utf8')) as Array<{ id: string; config?: { allowIdleSelection?: boolean } }>
  const presetPatch = production.find(row => row.id === 'agent-preset-registry')
  expect(presetPatch?.config?.allowIdleSelection).toBe(true)
  const scaffold = await launchWebScaffold()
  // Declare a keyless catalog through the real settings seam; no model stream is issued.
  await scaffold.ctx.settings.update('llm-pi-ai', { providers: {
    'embedded-gateway': {
      displayName: 'Embedded Gateway', api: 'openai-completions', baseURL: 'https://embedded.invalid/v1',
      models: [{ id: 'embedded-flash', name: 'Embedded Flash' }, { id: 'embedded-pro', name: 'Embedded Pro' }],
    },
  } })
  await writeFile(join(scaffold.workspaceCwd, 'embedded-notes.txt'), 'EMBEDDED_FILE_PREVIEW\n')
  const evidence = process.env.DSH_UI_EVIDENCE_DIR
    ?? fileURLToPath(new URL('../../../.artifacts/screenshots/embedded-workflow', import.meta.url))
  await mkdir(evidence, { recursive: true })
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
    const fixture = await createChatScrollFixture({ markerPrefix: 'EMBEDDED_WORKFLOW', title: 'Embedded workflow', turns: 2 })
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
      </script><style>body { margin: 0 }</style><iframe src="/" style="border:0;width:100%;height:950px"></iframe>` }))
    await page.goto(parentUrl)
    const frame = page.frameLocator('iframe')
    const column = frame.locator('[data-rightbar-col]')
    const expandedPanel = column.locator('[data-sidebar-right-panel][data-sidebar-right-open]')
    const fullscreenPanel = column.locator('[data-sidebar-right-panel="fullscreen"][data-sidebar-right-open]')
    const pushPanel = column.locator('[data-sidebar-right-panel="push"][data-sidebar-right-open]')
    const openWorkspace = () => page.evaluate(() => document.querySelector('iframe')!.contentWindow!
      .postMessage({ type: 'wangh:dsh:open-panel', panel: 'workspace' }, location.origin))
    await frame.getByText(fixture.markers.assistant(2), { exact: false }).waitFor({ timeout: 30_000 })
    await expect.poll(() => page.evaluate(() => Reflect.get(window, '__testMessages'))).toEqual(expect.arrayContaining([
      expect.objectContaining({ type: 'wangh:dsh:runtime-state', sessionId: sourceId, ready: true }),
    ]))
    await openWorkspace()
    await pushPanel.locator('[data-files-body]').getByRole('button', { name: 'embedded-notes.txt', exact: true }).waitFor()
    await frame.locator('[data-turn-tail="2"]').getByRole('button', { name: 'Branch into a new conversation', exact: true }).click()
    await expect.poll(() => page.evaluate(() => Reflect.get(window, '__testMessages')), { timeout: 15_000 }).toEqual(expect.arrayContaining([
      expect.objectContaining({ type: 'wangh:dsh:chat-rebound', requestId: 'branch-browser-test' }),
    ]))
    const childId = SessionId(await page.evaluate(() => Reflect.get(window, '__testTarget').sessionId as string))
    expect(childId).not.toBe(sourceId)
    const branch = scaffold.ctx.sessions.get(childId)!
    // rc.1 ordinary forks retain the event prefix and cwd without subagent parent lineage.
    expect(branch.header.parentSession).toBeUndefined()
    expect(branch.header.cwd).toBe(scaffold.workspaceCwd)
    expect(branch.inheritedEventCount).toBeGreaterThan(0)
    expect(branch.snapshotEvents().slice(0, branch.inheritedEventCount))
      .toEqual(scaffold.ctx.sessions.get(sourceId)!.snapshotEvents().slice(0, branch.inheritedEventCount))
    await frame.getByText(fixture.markers.assistant(2), { exact: false }).waitFor()
    const childFrame = page.frames().find(candidate => candidate !== page.mainFrame())!
    await childFrame.evaluate(() => location.reload())
    await frame.getByText(fixture.markers.assistant(2), { exact: false }).waitFor({ timeout: 30_000 })
    const selectMode = async (current: string, next: string) => {
      await frame.getByRole('button', { name: current, exact: true }).click()
      const response = page.waitForResponse(value => new URL(value.url()).pathname === '/api/agentPresets/select')
      await frame.getByRole('menuitem').filter({ has: frame.getByText(next, { exact: true }) }).click()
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

    const input = frame.locator('[data-composer-input][contenteditable="true"]').last()
    await input.fill('EMBEDDED_IDLE_DRAFT')
    await frame.getByRole('button', { name: /^Select model/ }).click()
    await frame.getByRole('menuitem', { name: /^Model/ }).click()
    const [selected] = await Promise.all([
      page.waitForResponse(value => new URL(value.url()).pathname === '/api/session/selectModel'),
      frame.getByRole('menuitemradio', { name: /Embedded Pro/ }).click(),
    ])
    expect(await selected.json()).toMatchObject({ result: { ok: true } })
    await page.keyboard.press('Escape')
    await page.keyboard.press('Escape')
    await expect.poll(() => input.textContent()).toBe('EMBEDDED_IDLE_DRAFT')
    expect(scaffold.ctx.sessionProjections.snapshot(scaffold.ctx.sessions.get(childId)!).values.modelSelection?.next)
      .toMatchObject({ provider: 'embedded-gateway', model: 'embedded-pro' })

    // The embedded-only edit entry remains usable at idle and cancelling it keeps the independent composer draft.
    await frame.getByRole('button', { name: 'Edit message', exact: true }).click()
    const editor = frame.getByRole('textbox', { name: 'Edit message', exact: true })
    await editor.fill('EMBEDDED_REVISED_MESSAGE')
    expect(await editor.inputValue()).toBe('EMBEDDED_REVISED_MESSAGE')
    await frame.getByRole('button', { name: 'Cancel', exact: true }).click()
    await expect.poll(() => input.textContent()).toBe('EMBEDDED_IDLE_DRAFT')

    await openWorkspace()
    await column.locator('[data-files-body]:visible').getByRole('button', { name: 'embedded-notes.txt', exact: true }).click()
    const preview = column.locator('[data-textpreview-body]:visible')
    await preview.getByText('EMBEDDED_FILE_PREVIEW', { exact: true }).waitFor()
    const backToChat = frame.getByRole('button', { name: 'Back to conversation', exact: true })
    const toggleSidebar = () => page.evaluate(() => document.querySelector('iframe')!.contentWindow!
      .postMessage({ type: 'wangh:dsh:open-panel', panel: 'sidebar' }, location.origin))
    await pushPanel.waitFor()
    await backToChat.waitFor({ state: 'hidden' })
    await column.locator('[data-sidebar-right-mode="fullscreen"]:visible').click()
    await fullscreenPanel.waitFor()
    await column.locator('[data-dockkit-split-button]:visible').click()
    await expect.poll(() => expandedPanel.locator('[data-dockkit-pane]:visible').count()).toBe(2)
    const fileEditor = preview.getByRole('textbox')
    await preview.getByRole('button', { name: 'Edit', exact: true }).click()
    await fileEditor.fill('UNSAVED_FILE_DRAFT')
    await backToChat.click({ timeout: 5000 })
    await pushPanel.waitFor()
    await input.click()
    await expect.poll(() => input.textContent()).toBe('EMBEDDED_IDLE_DRAFT')
    await expect.poll(() => fileEditor.inputValue()).toBe('UNSAVED_FILE_DRAFT')
    await page.setViewportSize({ width: 320, height: 1000 })
    await fullscreenPanel.waitFor()
    await backToChat.click()
    await expandedPanel.waitFor({ state: 'hidden' })
    await input.click()
    await expect.poll(() => input.textContent()).toBe('EMBEDDED_IDLE_DRAFT')
    await toggleSidebar()
    await fullscreenPanel.waitFor()
    await expect.poll(() => fileEditor.inputValue()).toBe('UNSAVED_FILE_DRAFT')
    await preview.getByRole('button', { name: 'Cancel', exact: true }).click()
    await childFrame.evaluate(() => location.reload())
    await fullscreenPanel.waitFor({ timeout: 30_000 })
    await backToChat.click()
    await expandedPanel.waitFor({ state: 'hidden' })
    await input.click()
    await expect.poll(() => input.textContent()).toBe('EMBEDDED_IDLE_DRAFT')
    await page.setViewportSize({ width: 1680, height: 1000 })
    await toggleSidebar()
    await pushPanel.waitFor()
    await preview.getByText('EMBEDDED_FILE_PREVIEW', { exact: true }).waitFor()
    await toggleSidebar()
    await expandedPanel.waitFor({ state: 'hidden' })
    await childFrame.evaluate(() => location.reload())
    await input.waitFor({ timeout: 30_000 })
    await column.locator('[data-sidebar-right-panel]').waitFor({ state: 'attached' })
    expect(await expandedPanel.count()).toBe(0)
    await toggleSidebar()
    await pushPanel.waitFor()
    await input.fill('@embedded-notes')
    await frame.getByRole('option', { name: /embedded-notes\.txt/ }).click()
    await expect.poll(() => input.locator('[data-composer-chip="reference"]').allTextContents()).toEqual(['embedded-notes.txt'])
    // A real document reload restores the semantic capsule from the existing conversation key.
    await childFrame.evaluate(() => location.reload())
    await expect.poll(() => input.locator('[data-composer-chip="reference"]').allTextContents(), { timeout: 30_000 })
      .toEqual(['embedded-notes.txt'])
    const geometry = []
    for (const width of [1680, 390]) {
      await page.setViewportSize({ width, height: 1000 })
      await input.waitFor()
      await expect.poll(() => frame.locator('[data-embedded][data-animating]').count()).toBe(0)
      const measured = await childFrame.evaluate(() => {
        const seat = document.querySelector<HTMLElement>('[data-composer-seat]')!
        const card = document.querySelector<HTMLElement>('[data-composer-card]')!
        const tabs = document.querySelector<HTMLElement>('[class*="viewTabs"]')
        const box = card.getBoundingClientRect()
        const main = card.closest<HTMLElement>('[class*="centerCol"]')!.getBoundingClientRect()
        const panel = document.querySelector<HTMLElement>('[data-sidebar-right-panel]')!
        const panelBox = panel.getBoundingClientRect()
        const shell = document.querySelector<HTMLElement>('div[data-embedded]')!
        const paragraphs = [...document.querySelectorAll('p')].filter(p => p.textContent?.startsWith('Turn 2 deliberately')
          || p.textContent?.startsWith('The closing paragraph'))
        const lines = paragraphs.flatMap(p => {
          const range = document.createRange(); range.selectNodeContents(p)
          return [...range.getClientRects()].map(rect => ({ left: rect.left, right: rect.right, width: rect.width }))
        })
        return { width: innerWidth, card: { left: box.left, right: box.right, bottom: box.bottom },
          main: { left: main.left, right: main.right }, panel: { left: panelBox.left, right: panelBox.right, mode: panel.dataset.sidebarRightPanel },
          grid: getComputedStyle(shell).gridTemplateColumns, lines,
          composerZ: getComputedStyle(seat).zIndex, tabsGap: tabs === null ? null : getComputedStyle(tabs).gap,
          horizontalOverflow: document.documentElement.scrollWidth > innerWidth }
      })
      geometry.push(measured)
      await writeFile(join(evidence, 'geometry.json'), JSON.stringify({ browser: browser.version(), geometry }, null, 2))
      expect(measured.card.left).toBeGreaterThanOrEqual(0)
      expect(measured.card.right).toBeLessThanOrEqual(measured.width)
      expect(measured.horizontalOverflow).toBe(false)
      expect(measured.composerZ).toBe('9')
      if (width >= 768) {
        expect(measured.panel.mode).toBe('push')
        expect(measured.main.right).toBeLessThanOrEqual(measured.panel.left + 1)
        expect(measured.card.left).toBeGreaterThanOrEqual(measured.main.left)
        expect(measured.card.right).toBeLessThanOrEqual(measured.main.right)
        expect(measured.lines.length).toBeGreaterThan(0)
        for (const line of measured.lines) {
          expect(line.left).toBeGreaterThanOrEqual(measured.main.left)
          expect(line.right).toBeLessThanOrEqual(measured.main.right)
        }
      }
      await page.screenshot({ path: join(evidence, `iframe-${width}.png`), fullPage: true })
    }
    await writeFile(join(evidence, 'geometry.json'), JSON.stringify({ browser: browser.version(), geometry }, null, 2))
    expect(diagnostic.filter(line => line.startsWith('pageerror '))).toEqual([])
  } catch (error) {
    await page.screenshot({ path: join(evidence, 'failure.png'), fullPage: true })
    console.error('EMBEDDED DIAGNOSTIC', diagnostic, await page.locator('iframe').evaluate(element => {
      const host = (element as HTMLIFrameElement).contentWindow!
      return { body: host.document.body.innerText, base: host.document.baseURI,
        target: Reflect.get(host, '__DSH_SESSION_ID__'), lastMessage: Reflect.get(host, '__testLastMessage') }
    }))
    throw error
  } finally {
    try { await browser.close() } finally { await scaffold.close() }
  }
}, 150_000)
