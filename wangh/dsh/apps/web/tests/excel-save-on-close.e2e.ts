/** Open Files and commit a native Univer cell through the document tab's close button. */
import { readFile, writeFile } from 'node:fs/promises'
import { join } from 'node:path'
import { strFromU8, unzipSync } from 'fflate'
import { chromium } from 'playwright'
import { expect, it, onTestFinished } from 'vitest'
import { excelFixture } from '../../../packages/client/ui-sidebar-documentpreview/tests/excel-fixture.ts'
import { createChatScrollFixture } from './chat-scroll-fixture.ts'
import { launchWebScaffold, seedSession } from './scaffold.ts'
import { newEnglishPage } from './support.ts'

it('writes an active XLSX cell to the original workspace file before closing', async () => {
  const scaffold = await launchWebScaffold()
  onTestFinished(() => scaffold.close())
  const browser = await chromium.launch()
  onTestFinished(() => browser.close())
  const fixture = await createChatScrollFixture({ markerPrefix: 'EXCEL_CLOSE', title: 'Excel close', turns: 1 })
  const sessionId = await seedSession(scaffold, fixture.log, 'excel-save-on-close', 'standard')
  const name = 'budget.xlsx'
  const path = join(scaffold.workspaceCwd, name)
  await writeFile(path, await excelFixture())
  const page = await newEnglishPage(browser)
  await page.addInitScript(({ sessionId, root }) => {
    if (window === window.parent) return
    Object.assign(window, { __DSH_EMBEDDED__: true, __DSH_BASE_PATH__: '/', __DSH_SESSION_ID__: sessionId,
      __DSH_WORKSPACE_ROOT__: root, __WANGH_WORKSPACE__: { sessionId, root, chatId: sessionId, chatPath: `/c/${sessionId}` } })
  }, { sessionId, root: scaffold.workspaceCwd })
  const upload = Promise.withResolvers<undefined>()
  const version = '"original"'
  await page.route('**/_wangh/workspace/download**', async (route) => {
    expect(new URL(route.request().url()).searchParams.get('path')).toBe(path)
    await route.fulfill({ body: await readFile(path), headers: { ETag: version } })
  })
  await page.route('**/_wangh/workspace/upload**', async (route) => {
    expect(new URL(route.request().url()).searchParams.get('directory')).toBe(scaffold.workspaceCwd)
    expect(route.request().headers()['if-match']).toBe(version)
    const body = route.request().postDataBuffer()!
    const request = new Response(new Uint8Array(body), { headers: { 'Content-Type': route.request().headers()['content-type']! } })
    const file = (await request.formData()).get('file') as File
    expect(file.name).toBe(name)
    await upload.promise
    await writeFile(path, new Uint8Array(await file.arrayBuffer()))
    await route.fulfill({ json: {} })
  })
  onTestFinished(() => { upload.resolve(undefined) })
  await page.goto(scaffold.authenticatedUrl)
  const host = new URL('/__excel-save-on-close', scaffold.baseUrl).href
  await page.route(host, route => route.fulfill({ contentType: 'text/html', body:
    '<style>body { margin: 0 }iframe { border: 0; width: 100%; height: 100vh }</style><iframe src="/"></iframe>' }))
  await page.goto(host)
  const frame = page.frameLocator('iframe')
  await frame.getByText(fixture.markers.assistant(1), { exact: false }).waitFor({ timeout: 12_000 })
  await page.evaluate(() => {
    document.querySelector('iframe')!.contentWindow!
      .postMessage({ type: 'wangh:dsh:open-panel', panel: 'workspace' }, location.origin)
  })
  const file = frame.locator('[data-files-body]:visible').getByRole('button', { name, exact: true })
  await file.click({ timeout: 8_000 })
  const workbook = frame.locator('[data-univer-workbook]:visible')
  await workbook.getByRole('button', { name: 'Edit', exact: true }).click()
  const canvas = workbook.locator('canvas[data-u-unit-id="workbook"]')
  await canvas.dblclick({ position: { x: 225, y: 108 }, timeout: 12_000 })
  const editor = workbook.locator('[data-u-comp="editor"]:not([contenteditable])')
  await editor.waitFor({ state: 'visible', timeout: 8_000 })
  await page.keyboard.press('ControlOrMeta+A')
  await page.keyboard.type('98765')
  const close = frame.getByRole('tab', { name: new RegExp(`^${name.replace('.', '\\.')}`) }).locator('[data-dockkit-tab-close]')
  await Promise.all([
    page.waitForRequest('**/_wangh/workspace/upload**', { timeout: 8_000 }),
    close.click({ timeout: 8_000 }),
  ])
  expect(await close.count()).toBe(1)
  expect(await workbook.getByRole('button', { name: 'Saving…', exact: true }).isEnabled()).toBe(false)
  await close.click()
  upload.resolve(undefined)
  await close.waitFor({ state: 'detached' })
  const worksheet = unzipSync(await readFile(path))['xl/worksheets/sheet1.xml']!
  expect(strFromU8(worksheet)).toMatch(/<c\b[^>]*\br="B3"[^>]*>\s*<v>98765<\/v>\s*<\/c>/)
})
