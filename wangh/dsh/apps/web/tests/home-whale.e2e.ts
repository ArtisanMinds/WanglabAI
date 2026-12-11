/** Real-profile regression: no decorative home canvas or animation requests. */
import { mkdir, mkdtemp } from 'node:fs/promises'
import { join } from 'node:path'
import { fileURLToPath } from 'node:url'
import { chromium, type Browser, type Page } from 'playwright'
import { afterAll, beforeAll, describe, expect, it } from 'vitest'
import { launchWebScaffold, watchConsole, type WebScaffold } from './scaffold.ts'
import { ZH_BROWSER_LOCALE } from './support.ts'

const artifacts = fileURLToPath(new URL('../../../.artifacts/home-whale/', import.meta.url))

describe('undecorated home in the default web profile', () => {
  let scaffold: WebScaffold
  let browser: Browser
  let page: Page
  let consoleState: ReturnType<typeof watchConsole>
  let captureDir: string
  const animationRequests: string[] = []

  beforeAll(async () => {
    await mkdir(artifacts, { recursive: true })
    captureDir = await mkdtemp(join(artifacts, 'run-'))
    scaffold = await launchWebScaffold({ firstUse: true })
    browser = await chromium.launch()
    page = await browser.newPage({ viewport: { width: 1440, height: 960 }, locale: ZH_BROWSER_LOCALE })
    page.on('request', request => {
      if (/breach-atlas|home-whale|orca[.]mp4/iu.test(request.url())) animationRequests.push(request.url())
    })
    consoleState = watchConsole(page)
    await page.goto(scaffold.authenticatedUrl)
    await page.locator('[data-composer-input]').waitFor()
  }, 120_000)

  afterAll(async () => {
    try { await browser?.close() } finally { await scaffold?.close() }
  })

  it('keeps the native composer and clear background in light, dark and narrow layouts', async () => {
    const settings = scaffold.ctx.get('settings')!
    const input = page.locator('[data-composer-input]')
    for (const theme of ['light', 'dark'] as const) {
      await settings.update('ui-theme', { preference: theme })
      await expect.poll(() => page.locator('body').getAttribute('data-ds-dark-theme')).toBe(theme === 'dark' ? '' : null)
      const surface = page.locator('[data-conversation-content]')
      const box = (await surface.boundingBox())!
      await page.mouse.click(box.x + 12, box.y + 80)
      await page.mouse.click(box.x + box.width - 12, box.y + 140)
      await page.waitForTimeout(350)
      expect(await page.locator('[data-home-whale]').count()).toBe(0)
      expect(await surface.locator('canvas').count()).toBe(0)
      expect((await input.boundingBox())!.height).toBeGreaterThan(0)
      expect(await page.locator('[data-composer-seat]').count()).toBe(1)
      await input.fill('保留这个试用草稿')
      expect(await input.innerText()).toBe('保留这个试用草稿')
      await input.fill('')
      await page.screenshot({ path: `${captureDir}/${theme}.png` })
    }
    await page.setViewportSize({ width: 390, height: 844 })
    expect(await page.locator('[data-home-whale]').count()).toBe(0)
    expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(390)
    await page.screenshot({ path: `${captureDir}/narrow.png` })
    expect(animationRequests).toEqual([])
    expect(consoleState.pageErrors).toEqual([])
    expect(consoleState.warnings).toEqual([])
  })
})
