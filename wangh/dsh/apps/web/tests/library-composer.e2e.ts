import { readFile } from 'node:fs/promises'
import { fileURLToPath } from 'node:url'
import { chromium, type Locator } from 'playwright'
import { expect, it, onTestFinished } from 'vitest'
import { fixtureUserPrompts, launchWebScaffold, selectedSessionFixture, watchConsole, webSnapshotMode } from './scaffold.ts'
import { ZH_BROWSER_LOCALE } from './support.ts'

const FIXTURE = fileURLToPath(new URL('../../../snapshots/web/deepseek-messages-chat/session.v3.jsonl', import.meta.url))

function setColumnWidth(column: Locator, width: number) {
  return column.evaluate((element, value) => {
    element.style.width = `${value}px`
    element.style.marginInline = 'auto'
  }, width)
}

function headlineGeometry(headline: Locator) {
  return headline.evaluate((element) => {
    const column = element.closest('[data-paper-conversation]')!
    const composer = column.querySelector('[data-composer-card]')!
    const text = document.createRange()
    text.selectNodeContents(element)
    const center = (rect: DOMRect) => rect.left + rect.width / 2
    const columnCenter = center(column.getBoundingClientRect())
    return {
      offsetFromColumn: center(text.getBoundingClientRect()) - columnCenter,
      offsetFromComposer: center(text.getBoundingClientRect()) - center(composer.getBoundingClientRect()),
      lineOffsets: Array.from(text.getClientRects(), rect => center(rect) - columnCenter),
    }
  })
}

async function checkHeadline(column: Locator, label: string, longLabel: string) {
  const headline = column.getByText(label, { exact: true })
  for (const width of [280, 360, 440, 580]) {
    await setColumnWidth(column, width)
    const geometry = await headlineGeometry(headline)
    expect(geometry.offsetFromColumn, `${label}, ${width}px column`).toBeCloseTo(0, 1)
    expect(geometry.offsetFromComposer, `${label}, ${width}px composer`).toBeCloseTo(0, 1)
  }

  await setColumnWidth(column, 280)
  // A longer translation must wrap even when it has no word separators.
  await headline.evaluate((element, value) => { element.textContent = value }, longLabel)
  const wrappedHeadline = column.getByText(longLabel, { exact: true })
  const wrapped = await headlineGeometry(wrappedHeadline)
  expect(wrapped.lineOffsets.length).toBeGreaterThan(1)
  for (const offset of wrapped.lineOffsets) expect(offset).toBeCloseTo(0, 1)
  await wrappedHeadline.evaluate((element, value) => { element.textContent = value }, label)
}

it.skipIf(webSnapshotMode() === 'record')('adapts the Library conversation to its column and replaces the headline on the first turn', async () => {
  const replayFixture = await selectedSessionFixture(FIXTURE, false)
  const scaffold = await launchWebScaffold({
    replayFixture,
    compareReplaySession: false,
    replayProviders: [{
      id: 'deepseek-messages', name: 'DeepSeek',
      models: [{
        id: 'deepseek-v4-flash', name: 'DeepSeek-V4-Flash',
        contextWindow: 1_000_000, defaultMaxTokens: 256_000,
        reasoningEfforts: ['off', 'low', 'high', 'max'], defaultReasoningEffort: 'high',
      }],
    }],
  })
  onTestFinished(() => scaffold.close())
  await scaffold.ctx.agentDefaultModel.saveSelection({ provider: 'deepseek-messages', model: 'deepseek-v4-flash' })
  const browser = await chromium.launch({ ignoreDefaultArgs: ['--hide-scrollbars'] })
  onTestFinished(() => browser.close())
  const openLibraryConversation = async (locale: string) => {
    const page = await browser.newPage({ viewport: { width: 1280, height: 800 }, locale })
    page.setDefaultTimeout(10_000)
    const { pageErrors } = watchConsole(page)
    await page.addInitScript(({ workspace, locale }) => {
      Object.assign(window, {
        __DSH_EMBEDDED__: true,
        __DSH_SESSION_ID__: `library-composer-${locale}`,
        __DSH_WORKSPACE_ROOT__: workspace,
        __DSH_CONVERSATION_HEADING__: 'Library conversation',
      })
    }, { workspace: scaffold.workspaceCwd, locale })
    await page.goto(scaffold.authenticatedUrl)
    await page.locator('[data-composer-card]').waitFor()
    await page.evaluate(() => document.fonts.ready.then(() => {}))
    return { page, pageErrors }
  }

  const english = await openLibraryConversation('en-US')
  await checkHeadline(english.page.locator('[data-paper-conversation]'), 'Create Future Here', 'CreateFutureHere'.repeat(4))
  expect(english.pageErrors).toEqual([])
  await english.page.close()

  const { page, pageErrors } = await openLibraryConversation(ZH_BROWSER_LOCALE)
  const column = page.locator('[data-paper-conversation]')
  const headline = column.getByText('在这里创造未来', { exact: true })
  await checkHeadline(column, '在这里创造未来', '在这里创造未来'.repeat(4))
  const input = column.locator('[data-composer-input]')
  const workspace = column.getByRole('button', { name: /访问模式，当前：工作区/ })
  const extensions = column.getByRole('button', { name: '拓展', exact: true })
  const model = column.getByRole('button', { name: /^选择模型/ })
  const modelMenu = page.getByRole('menu', { name: /模型/ })
  await setColumnWidth(column, 580)
  await workspace.getByText('工作区', { exact: true }).waitFor()
  await extensions.getByText('拓展', { exact: true }).waitFor()
  await model.click()
  const wideMenu = await modelMenu.boundingBox()
  expect(wideMenu?.width).toBe(352)

  await setColumnWidth(column, 360)
  await extensions.getByText('拓展', { exact: true }).waitFor({ state: 'hidden' })
  await workspace.getByText('工作区', { exact: true }).waitFor({ state: 'hidden' })
  await expect.poll(async () => (await modelMenu.boundingBox())?.width).toBe(312)
  const narrowMenu = await modelMenu.boundingBox()
  const narrowColumn = await column.boundingBox()
  expect(narrowMenu!.x).toBeGreaterThan(narrowColumn!.x)
  expect(narrowMenu!.x + narrowMenu!.width).toBeLessThan(narrowColumn!.x + narrowColumn!.width)
  await page.keyboard.press('Escape')

  await workspace.hover()
  await page.getByRole('tooltip', { name: '允许在工作区内修改文件。' }).waitFor()
  await workspace.click()
  await page.getByRole('menuitem', { name: '工作区', exact: true }).waitFor()
  await headline.click()
  await extensions.hover()
  await page.getByRole('tooltip', { name: /按需调用的拓展/ }).waitFor()
  await extensions.click()
  await expect.poll(() => extensions.getAttribute('aria-expanded')).toBe('true')
  await headline.click()

  const prompts = fixtureUserPrompts(await readFile(replayFixture, 'utf8'))
  await input.fill(prompts[0]!)
  await input.press('Enter')
  await headline.waitFor({ state: 'detached' })
  await column.getByText('MESSAGES_WEB_READY', { exact: true }).waitFor()
  const dock = column.locator('[data-composer-dock]')
  await dock.locator('[data-composer-stat="usage"]').waitFor()
  const composer = await column.locator('[data-composer-card]').boundingBox()
  const statistics = await dock.boundingBox()
  expect(statistics!.y).toBeGreaterThanOrEqual(composer!.y + composer!.height)
  expect(narrowColumn!.y + narrowColumn!.height - statistics!.y - statistics!.height).toBeGreaterThanOrEqual(8)
  expect(await dock.evaluate(element => element.scrollWidth <= element.clientWidth)).toBe(true)
  expect(await column.evaluate(element => element.scrollWidth <= element.clientWidth)).toBe(true)
  expect(pageErrors).toEqual([])
})
