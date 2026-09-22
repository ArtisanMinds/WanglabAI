import { fileURLToPath } from 'node:url'
import { readFile } from 'node:fs/promises'
import type { Browser, Page } from 'playwright'
import { chromium } from 'playwright'
import { afterAll, beforeAll, describe, expect, it, onTestFailed } from 'vitest'
import { createMessage, createUserMessage } from '@deepseek-ai/dsh-llm'
import { SESSION_FORMAT_VERSION, Session, SessionId } from '@deepseek-ai/dsh-session'
import type {} from '@deepseek-ai/dsh-session-title'
import {
  assertFixtureInventory,
  captureStableAria,
  compareOrRefreshGolden,
  launchWebScaffold,
  seedSession,
  watchConsole,
  webSnapshotMode,
  type WebScaffold,
} from './scaffold.ts'
import { newEnglishPage, saveFailureShot } from './support.ts'

const SNAPSHOT_DIR = fileURLToPath(new URL('./snapshots/markdown-cjk-strong', import.meta.url))
const UI_EXPECTED = fileURLToPath(new URL('./snapshots/markdown-cjk-strong/ui.expected.md', import.meta.url))
const EXPORT_EXPECTED = fileURLToPath(new URL('./snapshots/markdown-cjk-strong/office.expected.md', import.meta.url))
const REASONING_EXPECTED = fileURLToPath(new URL('./snapshots/markdown-cjk-strong/reasoning.expected.md', import.meta.url))
const MODE = webSnapshotMode()
const SEED_ID = 'markdown-cjk-strong-web-e2e'
const DONE = 'CJK_STRONG_DONE'
const EXPORT_ID = 'markdown-office-export'
const REASONING_ID = 'markdown-reasoning-only'
const EXPORT_TEXT = String.raw`## Spreadsheet export

$$\Delta x=-(J^{\mathsf T}J)^{-1}J^{\mathsf T}r+\frac{\|r(x)\|_2^2}{2}$$

| 项目 | 均值 | 方差 | A | B | C | D | E |
| --- | ---: | ---: | --- | --- | --- | --- | --- |
| 样本, "一" | -2.5 | 0.75 | 1 | 2 | 3 | 4 | 5 |`
const CASES = [
  ['**注意：**内容', '注意：', '注意：内容'],
  ['**Notice:**内容', 'Notice:', 'Notice:内容'],
  ['**事件中间件（waterfall）**实现', '事件中间件（waterfall）', '事件中间件（waterfall）实现'],
  ['**事件中间件(waterfall)**实现', '事件中间件(waterfall)', '事件中间件(waterfall)实现'],
  ['**句号。**后续', '句号。', '句号。后续'],
  ['**Period.**后续', 'Period.', 'Period.后续'],
  ['**提醒！**继续', '提醒！', '提醒！继续'],
  ['**Warning!**继续', 'Warning!', 'Warning!继续'],
] as const

/** Build one settled assistant reply covering CJK-adjacent strong punctuation boundaries. */
function markdownFixture(
  text = ['## CJK strong emphasis', '', ...CASES.flatMap(([markdown]) => [markdown, '']), DONE].join('\n'),
  title = 'CJK strong emphasis', reasoningOnly = false,
): string {
  const session = Session.create(SessionId('markdown-cjk-strong-source'))
  const eventTimeOrigin = new Date().setHours(12, 0, 0, 0)
  session.append('turn/start', { turn: 1 })
  const user = session.append('user/message', createUserMessage({
    content: [{ type: 'text', text: 'Render adjacent CJK strong emphasis.' }],
    source: { kind: 'user' },
  }), { surfaceOp: 'append' })
  session.append('session/title', {
    title,
    messageSeqs: [user.seq],
    source: { kind: 'fallback' },
  })
  session.append('step/start', { turn: 1, step: 1 })
  session.append('assistant/message', {
    turn: 1,
    step: 1,
    message: createMessage({
      role: 'assistant',
      content: [{
        type: reasoningOnly ? 'reasoning' : 'text',
        text,
      }],
      source: { kind: 'model', provider: 'fixture', model: 'fixture' },
    }),
  }, { surfaceOp: 'append' })
  session.append('step/end', { turn: 1, step: 1 })
  session.append('turn/end', { turn: 1, reason: { kind: 'completed' } })

  return [
    JSON.stringify({
      type: 'session',
      version: SESSION_FORMAT_VERSION,
      id: '{{sessionId}}',
      createdAt: 0,
      cwd: '{{cwd}}',
    }),
    ...session.events.map(event => JSON.stringify({
      ...event,
      time: eventTimeOrigin + event.seq * 1_000,
    })),
    '',
  ].join('\n')
}

describe('web e2e: CJK-adjacent Markdown strong emphasis', () => {
  let scaffold: WebScaffold
  let browser: Browser
  let page: Page
  let tripwire: ReturnType<typeof watchConsole>

  beforeAll(async () => {
    scaffold = await launchWebScaffold({})
    await seedSession(scaffold, markdownFixture(), SEED_ID)
    await seedSession(scaffold, markdownFixture(EXPORT_TEXT, 'Office export'), EXPORT_ID)
    await seedSession(scaffold, markdownFixture('Thinking line\n\n中文解释内容', 'Reasoning-only output', true), REASONING_ID)
    browser = await chromium.launch()
    page = await newEnglishPage(browser)
    tripwire = watchConsole(page)
    await page.goto(scaffold.baseUrl, { waitUntil: 'load' })
    await page.waitForSelector('[class*="frame"]', { timeout: 30_000 })
  }, 120_000)

  afterAll(async () => {
    await browser?.close()
    await scaffold?.close()
  })

  it.skipIf(MODE === 'record')('renders punctuation-terminated strong spans before adjacent CJK text', async () => {
    onTestFailed(() => saveFailureShot(page, 'web-e2e-markdown-cjk-strong'))
    const groupRow = page.locator('[role="treeitem"]').first()
    await groupRow.waitFor({ timeout: 15_000 })
    await groupRow.click()
    // Cold seeds use the workspace label until opened; creation order is newest first.
    const sessionRow = page.locator('[role="treeitem"][aria-selected]').nth(2)
    await sessionRow.waitFor({ timeout: 10_000 })
    await sessionRow.click()
    await expect.poll(() => page.getByText(DONE, { exact: true }).count(), { timeout: 15_000 }).toBe(1)

    const strong = page.locator('[class*="markdown"] strong')
    await expect.poll(() => strong.count(), { timeout: 10_000 }).toBe(CASES.length)
    expect(await strong.allTextContents()).toEqual(CASES.map(([, expected]) => expected))
    for (const [, , paragraph] of CASES) {
      expect(await page.getByText(paragraph, { exact: true }).count()).toBe(1)
    }

    const snapshot = (await captureStableAria(page, '[class*="centerCol"]', scaffold.workspaceCwd))
      .split(SEED_ID).join('{{seededId}}')
    await compareOrRefreshGolden(UI_EXPECTED, snapshot, MODE)
    expect(tripwire.pageErrors).toEqual([])
    expect(tripwire.warnings).toEqual([])
    await assertFixtureInventory(SNAPSHOT_DIR, ['ui.expected.md', 'office.expected.md', 'reasoning.expected.md'])
  }, 60_000)

  it('copies rich equations and spreadsheet columns, downloads CSV, and contains wide tables', async () => {
    onTestFailed(() => saveFailureShot(page, 'web-e2e-office-table-export'))
    const group = page.locator('[role="treeitem"]').first()
    if (await group.getAttribute('aria-expanded') !== 'true') await group.click()
    await page.locator('[role="treeitem"][aria-selected]').nth(1).click()
    await page.getByRole('table').waitFor()
    await page.context().grantPermissions(['clipboard-read', 'clipboard-write'])
    const block = page.getByRole('table').locator('../..')
    await block.hover()
    await block.getByRole('button', { name: 'Copy', exact: true }).click()
    await block.getByRole('button', { name: 'Copied', exact: true }).waitFor()
    const tabular = await page.evaluate(async () => {
      const item = (await navigator.clipboard.read())[0]!
      return { text: await (await item.getType('text/plain')).text(), html: await (await item.getType('text/html')).text() }
    })
    expect(tabular.text).toContain('项目\t均值\t方差')
    expect(tabular.text).toContain('-2.5\t0.75')
    expect(tabular.html).toContain('<table')
    expect(tabular.html).not.toContain('<button')

    const [download] = await Promise.all([
      page.waitForEvent('download'),
      block.getByRole('button', { name: 'Download CSV' }).click(),
    ])
    expect(download.suggestedFilename()).toBe('table.csv')
    const csv = await readFile((await download.path())!, 'utf8')
    expect(csv.startsWith('\uFEFF')).toBe(true)
    expect(csv).toContain('"样本, ""一""","-2.5","0.75"')

    await page.locator('[data-turn-tail]').getByRole('button', { name: 'Copy', exact: true }).click()
    await page.locator('[data-turn-tail]').getByRole('button', { name: 'Copied', exact: true }).waitFor()
    const html = await page.evaluate(async () => {
      const item = (await navigator.clipboard.read())[0]!
      return (await item.getType('text/html')).text()
    })
    expect(html).toContain('<math')
    expect(html).toContain('<mfrac')
    expect(html).not.toContain('katex-html')

    await page.setViewportSize({ width: 720, height: 900 })
    const sizes = await page.getByRole('table').locator('..').evaluate(element => ({
      width: element.getBoundingClientRect().width, scroll: element.scrollWidth, viewport: window.innerWidth,
    }))
    expect(sizes.width).toBeLessThan(sizes.viewport)
    expect(sizes.scroll).toBeGreaterThan(sizes.width)
    expect(await block.locator('[data-copy-ignore]').textContent()).toBe('')
    await block.getByRole('button', { name: 'Copy', exact: true }).waitFor()
    const content = await captureStableAria(page, '[data-chat-flow]', scaffold.workspaceCwd)
    await compareOrRefreshGolden(EXPORT_EXPECTED, content, MODE)
    expect(tripwire.pageErrors).toEqual([])
    await page.setViewportSize({ width: 1280, height: 900 })
  }, 60_000)

  it('keeps reasoning-only replies readable and exposes their turn metrics', async () => {
    const group = page.locator('[role="treeitem"]').first()
    if (await group.getAttribute('aria-expanded') !== 'true') await group.click()
    await page.locator('[role="treeitem"][aria-selected]').nth(0).click()
    await page.locator('[data-reasoning-markdown]').getByText('中文解释内容', { exact: true }).waitFor()
    expect(await page.locator('[data-turn-tail]').getByRole('button', { name: 'Usage', exact: true }).count()).toBe(1)
    const content = await captureStableAria(page, '[data-chat-flow]', scaffold.workspaceCwd)
    expect(content).toContain('中文解释内容')
    expect(content).toContain('Usage')
    await compareOrRefreshGolden(REASONING_EXPECTED, content, MODE)
    expect(tripwire.pageErrors).toEqual([])
  }, 60_000)
})
