// Keyless regression for standalone Details and embedded Files across Session changes.
import { mkdir, readFile, writeFile } from 'node:fs/promises'
import { fileURLToPath } from 'node:url'
import { join } from 'node:path'
import type { Browser, Page } from 'playwright'
import { chromium } from 'playwright'
import { afterAll, beforeAll, describe, expect, it, onTestFailed } from 'vitest'
import {
  acknowledgeReloadConnectionLoss, assertFixtureInventory, captureStableAria, compareOrRefreshGolden,
  fixtureUserPrompts, launchWebScaffold, seedBlankSession, seedSession, watchConsole, webSnapshotMode,
  type WebScaffold,
} from './scaffold.ts'
import { connectFreshWorkspace, newEnglishPage, saveFailureShot } from './support.ts'

const SNAPSHOT_DIR = fileURLToPath(new URL('./snapshots/details-session-lifecycle', import.meta.url))
const HANDLES_EXPECTED = join(SNAPSHOT_DIR, 'handles.expected.md')
const EMBEDDED_FILES_EXPECTED = join(SNAPSHOT_DIR, 'embedded-files.expected.md')
const FIXTURE = fileURLToPath(new URL('./snapshots/lifecycle-chrome/session.jsonl', import.meta.url))
const SEED_FIXTURE = fileURLToPath(new URL('./snapshots/seeded-history/seed.jsonl', import.meta.url))
const PROMPT = 'Reply with the single word LIGHTHOUSE and stop.'
const MODE = webSnapshotMode()

/** Last AppFrame grid track in CSS pixels. */
async function detailsTrack(page: Page): Promise<number> {
  return await appFrame(page).evaluate((element) => {
    const tracks = getComputedStyle(element).gridTemplateColumns.split(' ')
    return Number.parseFloat(tracks.at(-1) ?? 'NaN')
  })
}

/** First AppFrame grid track in CSS pixels. */
async function sidebarTrack(page: Page): Promise<number> {
  return await appFrame(page).evaluate((element) => {
    const tracks = getComputedStyle(element).gridTemplateColumns.split(' ')
    return Number.parseFloat(tracks[0] ?? 'NaN')
  })
}

/** AppFrame is the only product element with an inline grid track template. */
function appFrame(page: Page) {
  return page.locator('[style*="grid-template-columns"]').first()
}

/** Render the two column-resize handles without platform-dependent coordinates. */
async function handleSnapshot(page: Page): Promise<string> {
  const handles = await page.locator('[class*="handle"]').evaluateAll(elements =>
    elements.map(element => ({
      side: element.getAttribute('data-side'),
      cursor: getComputedStyle(element).cursor,
      pillGenerated: getComputedStyle(element, '::after').content !== 'none',
    })))
  return [
    '# AppFrame drag handles',
    '',
    ...handles.flatMap(handle => [
      `## ${handle.side}`,
      '',
      '- hit strip present: true',
      `- cursor: ${handle.cursor}`,
      `- pill generated: ${String(handle.pillGenerated)}`,
      '',
    ]),
  ].join('\n').trimEnd()
}

describe.skipIf(MODE === 'record')('web e2e: details panel follows the current Session lifecycle', () => {
  let scaffold: WebScaffold
  let browser: Browser
  let page: Page
  let tripwire: ReturnType<typeof watchConsole>

  beforeAll(async () => {
    const fixture = await readFile(FIXTURE, 'utf8')
    expect(fixtureUserPrompts(fixture)).toEqual([PROMPT])
    scaffold = await launchWebScaffold({ replayFixture: FIXTURE, paceMs: 5 })
    await seedSession(scaffold, await readFile(SEED_FIXTURE, 'utf8'), 'details-session-lifecycle-seed')
    browser = await chromium.launch()
    page = await newEnglishPage(browser)
    tripwire = watchConsole(page)
    await page.goto(scaffold.baseUrl, { waitUntil: 'load' })
    await appFrame(page).waitFor({ timeout: 30_000 })
    await connectFreshWorkspace(page, scaffold.workspaceCwd)
  }, 120_000)

  afterAll(async () => {
    await browser?.close()
    await scaffold?.close()
  })

  it('starts and reloads closed, then stays closed across Session ownership changes', async () => {
    onTestFailed(() => saveFailureShot(page, 'web-e2e-details-session-lifecycle'))
    const settled = scaffold.whenTurnSettled()
    const input = page.locator('textarea').first()
    await input.fill(PROMPT)
    await input.press('Enter')
    await settled
    await page.getByText('LIGHTHOUSE', { exact: true }).waitFor({ timeout: 15_000 })

    await expect.poll(() => detailsTrack(page), { timeout: 5_000 }).toBe(0)
    expect(await page.getByText('Details', { exact: true }).isVisible()).toBe(false)
    await compareOrRefreshGolden(HANDLES_EXPECTED, await handleSnapshot(page), MODE)

    const sidebarBefore = await sidebarTrack(page)
    const sidebarHandle = page.locator('[data-side="sidebar"]')
    const sidebarBox = await sidebarHandle.boundingBox()
    expect(sidebarBox).not.toBeNull()
    const dragStartX = sidebarBox!.x + sidebarBox!.width / 2
    await page.mouse.move(dragStartX, sidebarBox!.y + 200)
    await page.mouse.down()
    await page.mouse.move(dragStartX + 70, sidebarBox!.y + 200, { steps: 6 })
    await page.mouse.up()
    await expect.poll(() => sidebarTrack(page), { timeout: 5_000 }).toBe(sidebarBefore + 70)

    const warningStart = tripwire.warnings.length
    await page.reload({ waitUntil: 'load' })
    acknowledgeReloadConnectionLoss(tripwire, warningStart)
    await appFrame(page).waitFor({ timeout: 30_000 })
    await page.getByText('LIGHTHOUSE', { exact: true }).waitFor({ timeout: 15_000 })
    await expect.poll(() => detailsTrack(page), { timeout: 5_000 }).toBe(0)
    expect(await page.getByText('Details', { exact: true }).isVisible()).toBe(false)

    await page.getByRole('button', { name: /^(?:New session|新.*会话)$/ }).last().click()
    await page.getByText('Create Future Here', { exact: true }).waitFor({ timeout: 15_000 })
    await expect.poll(() => detailsTrack(page), { timeout: 5_000 }).toBe(0)
    expect(await page.getByText('Details', { exact: true }).isVisible()).toBe(false)

    const original = page.locator('[role=treeitem]').filter({ hasText: 'Reply with the single word' }).first()
    await original.click()
    await page.getByText('LIGHTHOUSE', { exact: true }).waitFor({ timeout: 15_000 })
    await expect.poll(() => detailsTrack(page), { timeout: 5_000 }).toBe(0)
    expect(await page.getByText('Details', { exact: true }).isVisible()).toBe(false)

    const ungrouped = page.getByText('Ungrouped', { exact: true })
    const ungroupedRow = ungrouped.locator('..').locator('..')
    const ungroupedSection = ungroupedRow.locator('..')
    await expect.poll(async () => {
      if (await ungroupedRow.getAttribute('aria-expanded') !== 'true') {
        await ungrouped.click()
        await page.waitForTimeout(50)
      }
      return await ungroupedRow.getAttribute('aria-expanded')
    }, { timeout: 5_000 }).toBe('true')
    const seeded = ungroupedSection.locator('[role="treeitem"]').nth(1)
    await seeded.click()
    await page.getByText('DONE', { exact: true }).waitFor({ timeout: 15_000 })
    await expect.poll(() => detailsTrack(page), { timeout: 5_000 }).toBe(0)
    expect(tripwire.pageErrors).toEqual([])
    expect(tripwire.warnings).toEqual([])
    await assertFixtureInventory(SNAPSHOT_DIR, ['handles.expected.md', 'embedded-files.expected.md'])
  }, 90_000)
})

describe.skipIf(MODE === 'record')('web e2e: embedded Files follow the selected directory', () => {
  let scaffold: WebScaffold
  let browser: Browser

  beforeAll(async () => {
    scaffold = await launchWebScaffold()
    browser = await chromium.launch()
  }, 120_000)

  afterAll(async () => {
    await browser?.close()
    await scaffold?.close()
  })

  it('keeps Files open on the actual child directory when an embedded draft is rebound', async () => {
    const root = join(scaffold.workspaceCwd, 'app')
    const childRoot = join(root, 'src')
    await mkdir(childRoot, { recursive: true })
    await writeFile(join(root, 'parent-only.txt'), 'Parent directory marker\n')
    await writeFile(join(childRoot, 'source-only.txt'), 'Source directory marker\n')
    const rootSession = 'embedded-directory-parent'
    const childSession = 'embedded-directory-child'
    await seedBlankSession(scaffold, rootSession, root)
    await seedBlankSession(scaffold, childSession, childRoot)
    const folders = [
      { id: 'app', name: 'app', label: 'app', root, parentId: null, projectId: null },
      { id: 'src', name: 'src', label: 'app/src', root: childRoot, parentId: null, projectId: null },
    ]
    const binding = {
      projectId: null, root, label: 'app', locked: false, chatPath: '/',
      folderId: 'app', sessionId: rootSession, folders,
    }
    const embeddedPage = await newEnglishPage(browser)
    const embeddedConsole = watchConsole(embeddedPage)
    onTestFailed(() => saveFailureShot(embeddedPage, 'web-e2e-embedded-directory-files'))
    await embeddedPage.addInitScript((workspace) => {
      Object.assign(window, {
        __DSH_EMBEDDED__: true,
        __DSH_BASE_PATH__: '/',
        __DSH_SESSION_ID__: workspace.sessionId,
        __DSH_WORKSPACE_ROOT__: workspace.root,
        __WANGH_WORKSPACE__: workspace,
      })
    }, binding)
    await embeddedPage.route('**/_wangh/workspace', async (route) => {
      const selection = route.request().postDataJSON() as { projectId: null; folderId: string }
      expect(selection.projectId).toBeNull()
      expect(['app', 'src']).toContain(selection.folderId)
      await route.fulfill({ json: selection.folderId === 'app' ? binding : {
        ...binding, root: childRoot, label: 'app/src', folderId: 'src', sessionId: childSession,
      } })
    })
    await embeddedPage.goto(scaffold.baseUrl, { waitUntil: 'load' })
    await embeddedPage.locator('[data-composer-card]').waitFor({ timeout: 30_000 })
    await embeddedPage.evaluate(() => {
      window.postMessage({ type: 'wangh:dsh:open-panel', panel: 'workspace' }, location.origin)
    })
    const files = embeddedPage.locator('[data-workspace-file-panel]')
    await files.locator('button[data-workspace-entry]').filter({ hasText: 'parent-only.txt' }).waitFor()
    await embeddedPage.getByRole('button', { name: 'Switch workspace', exact: true }).click()
    await embeddedPage.getByRole('dialog').getByRole('button', { name: 'app/src', exact: true }).click()
    await files.locator('button[data-workspace-entry]').filter({ hasText: 'source-only.txt' }).waitFor()
    expect(await files.locator('button[data-workspace-entry]').filter({ hasText: 'parent-only.txt' }).count()).toBe(0)
    expect(await embeddedPage.getByText('Create Future Here', { exact: true }).isVisible()).toBe(true)
    await compareOrRefreshGolden(EMBEDDED_FILES_EXPECTED,
      await captureStableAria(embeddedPage, '[data-workspace-file-panel]', scaffold.workspaceCwd), MODE)
    await embeddedPage.getByRole('button', { name: 'Close details', exact: true }).click()
    await files.waitFor({ state: 'detached' })
    await embeddedPage.getByRole('button', { name: 'Switch workspace', exact: true }).click()
    await embeddedPage.getByRole('dialog').getByRole('button', { name: 'app', exact: true }).click()
    await embeddedPage.getByRole('dialog').waitFor({ state: 'detached' })
    await embeddedPage.evaluate(() => {
      window.postMessage({ type: 'wangh:dsh:open-panel', panel: 'workspace' }, location.origin)
    })
    await files.locator('button[data-workspace-entry]').filter({ hasText: 'parent-only.txt' }).waitFor()
    expect(await files.locator('button[data-workspace-entry]').filter({ hasText: 'source-only.txt' }).count()).toBe(0)
    await embeddedPage.getByRole('button', { name: 'Close details', exact: true }).click()
    await files.waitFor({ state: 'detached' })
    expect(embeddedConsole.pageErrors).toEqual([])
  })
})
