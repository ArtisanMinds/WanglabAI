/** A message action previews, commits and refills through the shipped rewind plugin. */
import { chromium } from 'playwright'
import { mkdir } from 'node:fs/promises'
import { fileURLToPath } from 'node:url'
import { expect, it, onTestFinished } from 'vitest'
import { createChatScrollFixture } from './chat-scroll-fixture.ts'
import { launchWebScaffold, seedSession } from './scaffold.ts'
import { connectFreshWorkspace, newEnglishPage } from './support.ts'

it('rewinds a durable message by id and returns its text to the composer', async () => {
  const scaffold = await launchWebScaffold()
  onTestFinished(() => scaffold.close())
  const browser = await chromium.launch()
  onTestFinished(() => browser.close())
  const page = await newEnglishPage(browser)
  const fixture = await createChatScrollFixture({ markerPrefix: 'REWIND', title: 'Rewind', turns: 1 })
  await seedSession(scaffold, fixture.log, 'rewind-web-e2e')
  const calls: { path: string; payload: Record<string, unknown> }[] = []
  page.on('request', request => {
    const path = new URL(request.url()).pathname
    if (path.includes('/api/dsh-rewind/v1/')) calls.push({ path, payload: request.postDataJSON() })
  })
  await page.goto(scaffold.authenticatedUrl, { waitUntil: 'load' })
  await connectFreshWorkspace(page, scaffold.workspaceCwd, 'rewind')
  await page.getByRole('button', { name: 'Search sessions' }).click()
  await page.getByRole('textbox', { name: 'Search session names', exact: true }).fill(fixture.markers.user(1))
  const result = page.getByRole('tree', { name: 'Search results' }).getByRole('treeitem')
  await expect.poll(() => result.count(), { timeout: 60_000 }).toBe(1)
  await result.click()
  await page.getByText(fixture.markers.assistant(1), { exact: false }).last().waitFor()

  const trigger = page.getByRole('button', { name: 'Rewind to this message', exact: true })
  const dialog = page.getByRole('dialog', { name: 'Rewind to this message', exact: true })
  await trigger.click()
  await dialog.getByRole('button', { name: 'Cancel', exact: true }).click()
  await dialog.waitFor({ state: 'hidden' })
  expect(calls).toEqual([])

  await page.setViewportSize({ width: 390, height: 844 })
  await trigger.click()
  const option = dialog.getByRole('button', { name: /Rewind conversation only/ })
  const cancel = dialog.getByRole('button', { name: 'Cancel', exact: true })
  const bounds = await dialog.boundingBox()
  const optionBounds = await option.boundingBox()
  const cancelBounds = await cancel.boundingBox()
  expect(bounds!.x).toBeGreaterThanOrEqual(12)
  expect(bounds!.x + bounds!.width).toBeLessThanOrEqual(378)
  expect(optionBounds!.width).toBeGreaterThanOrEqual(bounds!.width - 33)
  expect(cancelBounds!.y).toBeGreaterThanOrEqual(optionBounds!.y + optionBounds!.height)
  const evidence = new URL('../../../.artifacts/', import.meta.url)
  await mkdir(evidence, { recursive: true })
  await page.screenshot({ path: fileURLToPath(new URL('rewind-page.png', evidence)) })
  await option.click()
  await expect.poll(() => page.locator('[data-composer-input]').innerText(), { timeout: 15_000 })
    .toContain(fixture.markers.user(1))
  expect(calls.map(call => call.path)).toEqual(['/api/dsh-rewind/v1/preview', '/api/dsh-rewind/v1/commit'])
  expect(calls[0]!.payload).toMatchObject({ sessionId: 'rewind-web-e2e', messageId: expect.any(String) })
  expect(calls[0]!.payload).not.toHaveProperty('seq')
  expect(calls[1]!.payload).toMatchObject({ ...calls[0]!.payload, headSeq: expect.any(Number), mode: 'conversation' })
  await expect.poll(() => page.getByText(fixture.markers.assistant(1), { exact: false }).count()).toBe(0)
})
