// Removing Plan Mode must leave recorded conversations readable without
// restoring the obsolete review card or command.
import { readFile } from 'node:fs/promises'
import { fileURLToPath } from 'node:url'
import { join } from 'node:path'
import type { Browser, Page } from 'playwright'
import { chromium } from 'playwright'
import { afterAll, beforeAll, describe, expect, it, onTestFailed } from 'vitest'
import {
  assertFixtureInventory, captureStableAria, compareOrRefreshGolden,
  launchWebScaffold, seedSession, watchConsole, webSnapshotMode, type WebScaffold,
} from './scaffold.ts'
import { newEnglishPage, saveFailureShot } from './support.ts'

const SNAPSHOT_DIR = fileURLToPath(new URL('./snapshots/plan-review', import.meta.url))
const FIXTURE = join(SNAPSHOT_DIR, 'session.jsonl')
const SIDEBAR_EXPECTED = join(SNAPSHOT_DIR, 'sidebar.expected.md')
const APPROVED_EXPECTED = join(SNAPSHOT_DIR, 'approved.expected.md')
const MODE = webSnapshotMode()
const SEED_ID = 'legacy-plan-review'

describe.skipIf(MODE === 'record')('web e2e: legacy Plan Mode history after removal', () => {
  let scaffold: WebScaffold
  let browser: Browser
  let page: Page
  let tripwire: ReturnType<typeof watchConsole>

  beforeAll(async () => {
    scaffold = await launchWebScaffold({
      replayFixture: fileURLToPath(new URL('./snapshots/plan-narrow-viewport/session.jsonl', import.meta.url)),
      replayProvidersOnly: true,
    })
    await seedSession(scaffold, await readFile(FIXTURE, 'utf8'), SEED_ID, 'standard')
    browser = await chromium.launch()
    page = await newEnglishPage(browser)
    tripwire = watchConsole(page)
    await page.goto(scaffold.baseUrl, { waitUntil: 'load' })
    await page.waitForSelector('[class*="frame"]', { timeout: 30_000 })
    await page.locator('[role="treeitem"]').first().click()
    await page.locator('[role="treeitem"]').nth(1).click()
    await page.getByText('DONE', { exact: true }).waitFor({ timeout: 15_000 })
  }, 120_000)

  afterAll(async () => {
    await browser?.close()
    await scaffold?.close()
  })

  it('opens the recorded conversation without a Plan Mode control or review takeover', async () => {
    onTestFailed(() => saveFailureShot(page, 'web-e2e-plan-review'))
    expect(await page.getByRole('button', { name: /Plan mode/ }).count()).toBe(0)
    expect(await page.locator('[data-plan-review-key]').count()).toBe(0)
    expect(await page.locator('[data-question-key]').count()).toBe(0)
    const selectedRow = page.locator('[role="treeitem"][aria-selected="true"]')
    expect(await selectedRow.locator('[data-state="warning"]').count()).toBe(0)
    await page.getByRole('button', { name: 'Select model', exact: true }).click()
    await page.getByRole('menuitem', { name: /^Model/ }).click()
    await page.getByRole('menuitemradio', { name: 'DeepSeek-V4-Flash', exact: true }).click()
    await expect.poll(() => page.locator('textarea').first().isEnabled(), { timeout: 10_000 }).toBe(true)
    const sidebar = await captureStableAria(page, '[role="treeitem"][aria-selected="true"]', scaffold.workspaceCwd)
    await compareOrRefreshGolden(SIDEBAR_EXPECTED, sidebar, MODE)
    const snapshot = await captureStableAria(page, '[class*="centerCol"]', scaffold.workspaceCwd)
    await compareOrRefreshGolden(APPROVED_EXPECTED, snapshot.split(SEED_ID).join('{{seededId}}'), MODE)
    await page.getByRole('button', { name: 'Commands', exact: true }).click()
    const menu = page.getByRole('listbox', { name: 'Trigger suggestions' })
    await menu.waitFor()
    expect(await menu.getByRole('option', { name: /^plan / }).count()).toBe(0)
    await page.keyboard.press('Escape')
    expect(tripwire.pageErrors).toEqual([])
    expect(tripwire.warnings).toEqual([])
  }, 200_000)

  it.skipIf(MODE === 'record')('keeps the fixture inventory closed', async () => {
    await assertFixtureInventory(SNAPSHOT_DIR, [
      'session.jsonl', 'sidebar.expected.md', 'approved.expected.md',
    ])
  })
})
