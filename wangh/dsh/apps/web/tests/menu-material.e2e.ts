/** Account and Session menus share material and keep macOS backings aligned and scoped. */
import { readFile } from 'node:fs/promises'
import { fileURLToPath } from 'node:url'
import { join } from 'node:path'
import { chromium, webkit, type Locator } from 'playwright'
import sharp from 'sharp'
import { expect, it, onTestFinished } from 'vitest'
import { captureStableAria, compareOrRefreshGolden, launchWebScaffold, seedSession, webSnapshotMode } from './scaffold.ts'

const expected = fileURLToPath(new URL('./expected/menu-material', import.meta.url))
const seed = new URL('../../../snapshots/web/seeded-history/session.v3.jsonl', import.meta.url)

it('keeps the view options menu anchored and dismissible through WebKit window resizing', async () => {
  const scaffold = await launchWebScaffold({})
  onTestFinished(() => scaffold.close())
  await seedSession(scaffold, await readFile(seed, 'utf8'), 'webkit-context-menu-session')
  const browser = await webkit.launch()
  onTestFinished(() => browser.close())
  const page = await browser.newPage({ viewport: { width: 1440, height: 1000 }, locale: 'en-US' })
  await page.goto(scaffold.authenticatedUrl, { waitUntil: 'load' })
  const anchor = page.getByRole('button', { name: 'View options', exact: true })
  await anchor.click()
  const menu = page.getByRole('menu').filter({ has: page.getByRole('menuitem', { name: 'Workspace Tree', exact: true }) })
  const spacing = async () => {
    const trigger = await anchor.boundingBox({ timeout: 1_000 })
    const panel = await menu.boundingBox({ timeout: 1_000 })
    if (trigger === null || panel === null) return null
    const viewport = page.viewportSize()!
    return {
      // The menu can be wider than the sidebar, so its left margin takes precedence over end alignment.
      horizontalOffset: Math.round(panel.x - Math.max(12, trigger.x + trigger.width - panel.width)),
      topGap: Math.round(panel.y - trigger.y - trigger.height),
      insideViewport: panel.x >= 12 && panel.y >= 12
        && panel.x + panel.width <= viewport.width - 12
        && panel.y + panel.height <= viewport.height - 12,
    }
  }
  const aligned = { horizontalOffset: 0, topGap: 4, insideViewport: true }
  await expect.poll(spacing).toEqual(aligned)
  await page.setViewportSize({ width: 1120, height: 700 })
  await expect.poll(spacing).toEqual(aligned)
  await page.keyboard.press('Escape')
  await menu.waitFor({ state: 'hidden' })

  await page.setViewportSize({ width: 740, height: 640 })
  await page.locator('[data-sidebar-opener]').click()
  await anchor.click()
  await expect.poll(spacing).toEqual(aligned)
  await page.getByRole('menuitem', { name: 'In one list', exact: true }).click()
  await menu.waitFor({ state: 'hidden' })
  await anchor.click()
  await menu.waitFor()
  await page.locator('[data-sidebar-mask]').click({ position: { x: 700, y: 500 } })
  await menu.waitFor({ state: 'hidden' })

  await page.setViewportSize({ width: 1200, height: 700 })
  const row = page.locator('[data-row-key="session:webkit-context-menu-session"]')
  await row.click({ button: 'right' })
  const contextMenu = page.locator('[data-context-menu][role="menu"]')
  await contextMenu.waitFor()
  await expect.poll(() => contextMenu.evaluate(node => node.contains(document.activeElement))).toBe(true)
  await page.keyboard.press('Escape')
  await contextMenu.waitFor({ state: 'hidden' })
})

it.each([{ name: 'Chromium', engine: chromium }, { name: 'WebKit', engine: webkit }])(
  'keeps a $name session hover card attached through sidebar scrolling and window resizing', async ({ engine }) => {
    const scaffold = await launchWebScaffold({})
    onTestFinished(() => scaffold.close())
    const fixture = await readFile(seed, 'utf8')
    for (let index = 0; index < 20; index += 1) {
      await seedSession(scaffold, fixture, `hover-card-${index}`)
    }
    const browser = await engine.launch()
    onTestFinished(() => browser.close())
    const page = await browser.newPage({ viewport: { width: 1440, height: 640 }, locale: 'en-US' })
    await page.goto(scaffold.authenticatedUrl, { waitUntil: 'load' })
    await page.getByRole('button', { name: 'View options', exact: true }).click()
    await page.getByRole('menuitem', { name: 'In one list', exact: true }).click()
    const row = page.locator('[data-row-key^="session:hover-card-"]').nth(4)
    await row.hover()
    const card = page.getByText('Idle', { exact: true }).locator('xpath=ancestor::div[parent::span[parent::body]][1]')
    await card.waitFor({ timeout: 5_000 })
    const spacing = async () => {
      const trigger = await row.boundingBox({ timeout: 1_000 })
      const panel = await card.boundingBox({ timeout: 1_000 })
      if (trigger === null || panel === null) return null
      const viewport = page.viewportSize()!
      return {
        gap: Math.round(panel.x - trigger.x - trigger.width),
        top: Math.round(panel.y - trigger.y),
        insideViewport: panel.x >= 8 && panel.y >= 8
          && panel.x + panel.width <= viewport.width - 8 && panel.y + panel.height <= viewport.height - 8,
      }
    }
    await expect.poll(spacing).toEqual({ gap: 8, top: 0, insideViewport: true })
    const scrollDistance = await row.evaluate((node) => {
      for (let parent = node.parentElement; parent !== null; parent = parent.parentElement) {
        if (parent.scrollHeight - parent.clientHeight < 10 || getComputedStyle(parent).overflowY !== 'auto') continue
        const previous = node.getBoundingClientRect().top
        parent.scrollTop += 10
        return previous - node.getBoundingClientRect().top
      }
      return 0
    })
    expect(scrollDistance).toBe(10)
    await expect.poll(spacing).toEqual({ gap: 8, top: 0, insideViewport: true })
    await card.hover()
    await page.waitForTimeout(300)
    expect(await card.isVisible()).toBe(true)
    await page.setViewportSize({ width: 1120, height: 640 })
    await expect.poll(spacing).toEqual({ gap: 8, top: 0, insideViewport: true })
    await page.mouse.move(1100, 550)
    await card.waitFor({ state: 'hidden' })

    await page.setViewportSize({ width: 740, height: 640 })
    await page.locator('[data-sidebar-opener]').click()
    await row.hover()
    await expect.poll(spacing).toEqual({ gap: 8, top: 0, insideViewport: true })
    await card.hover()
    await page.waitForTimeout(300)
    expect(await card.isVisible()).toBe(true)
    await page.mouse.move(720, 550)
    await card.waitFor({ state: 'hidden' })
  },
)

async function material(menu: Locator) {
  return menu.evaluate((node) => {
    const style = getComputedStyle(node)
    const background = getComputedStyle(node.querySelector(':scope > [aria-hidden="true"]')!)
    return { fill: background.backgroundColor, blur: background.backdropFilter, radius: style.borderRadius, shadow: style.boxShadow }
  })
}

it('shares menu transparency and blur across palettes and follows native menu bounds', async () => {
  const scaffold = await launchWebScaffold({})
  onTestFinished(() => scaffold.close())
  await seedSession(scaffold, await readFile(seed, 'utf8'), 'menu-material-session')
  const browser = await chromium.launch()
  onTestFinished(() => browser.close())
  const page = await browser.newPage({ viewport: { width: 1440, height: 1000 }, locale: 'en-US' })
  await page.addInitScript(() => {
    Object.defineProperty(globalThis, 'dshDesktop', { value: { protocolVersion: 1 } })
  })
  await page.goto(scaffold.authenticatedUrl, { waitUntil: 'load' })
  const account = page.getByRole('button', { name: 'Account menu', exact: true })
  await account.waitFor()

  const results: Record<string, Awaited<ReturnType<typeof material>>> = {}
  const masks: Record<string, { fill: string; blur: string }> = {}
  for (const platform of ['web', 'darwin']) {
    for (const dark of [false, true]) {
      await page.evaluate(({ platform, dark }) => {
        if (platform === 'darwin') document.documentElement.dataset.platform = platform
        else delete document.documentElement.dataset.platform
        document.body.toggleAttribute('data-ds-dark-theme', dark)
      }, { platform, dark })
      const overlayFill = await page.evaluate(() => {
        const overlay = document.createElement('div')
        overlay.style.background = 'var(--dsw-specific-menu)'
        document.body.appendChild(overlay)
        try { return getComputedStyle(overlay).backgroundColor } finally { overlay.remove() }
      })
      expect(overlayFill).toBe(platform === 'darwin'
        ? dark ? 'rgba(48, 49, 54, 0.94)' : 'rgba(248, 249, 250, 0.94)'
        : dark ? 'rgba(67, 69, 74, 0.45)' : 'rgba(248, 249, 250, 0.58)')
      await account.click()
      const menu = page.getByRole('menu').filter({ has: page.getByRole('menuitem', { name: 'Settings', exact: true }) })
      await menu.waitFor()
      const appearance = await material(menu)
      expect(appearance).toMatchObject({
        fill: dark ? 'rgba(67, 69, 74, 0.45)' : 'rgba(248, 249, 250, 0.58)',
        blur: 'blur(40px) saturate(1.5)',
      })
      expect(appearance.shadow).toContain(`${dark ? 'rgba(255, 255, 255, 0.16)' : 'rgba(0, 0, 0, 0.04)'} 0px 0px 0px 0.5px`)
      results[`${platform}-${dark ? 'dark' : 'light'}`] = appearance
      const backing = page.locator('[data-menu-backing]')
      if (platform === 'darwin') {
        await backing.waitFor({ state: 'visible' })
        for (const height of [950, 1000]) {
          await page.setViewportSize({ width: 1440, height })
          await expect.poll(async () => {
            const card = await menu.boundingBox()
            const base = await backing.boundingBox()
            return card !== null && base !== null
              && Math.abs(card.x - base.x) < 1 && Math.abs(card.y - base.y) < 1
              && Math.abs(card.width - base.width) < 1 && Math.abs(card.height - base.height) < 1
          }).toBe(true)
        }
        expect(await backing.evaluate(node => getComputedStyle(node).pointerEvents)).toBe('none')
      } else {
        expect(await backing.isVisible()).toBe(false)
      }
      await page.keyboard.press('Escape')
      await expect.poll(() => backing.count()).toBe(0)
      await account.click()
      await page.getByRole('menuitem', { name: 'Settings', exact: true }).click()
      const settings = page.getByRole('dialog', { name: 'Settings', exact: true })
      await settings.waitFor()
      const mask = await settings.locator('..').locator(':scope > [aria-hidden="true"]').evaluate((node) => {
        const style = getComputedStyle(node)
        return { fill: style.backgroundColor, blur: style.backdropFilter }
      })
      expect(mask).toEqual({ fill: dark ? 'rgba(0, 0, 0, 0.5)' : 'rgba(0, 0, 0, 0.24)', blur: 'none' })
      masks[`${platform}-${dark ? 'dark' : 'light'}`] = mask
      await page.keyboard.press('Escape')
      await settings.waitFor({ state: 'hidden' })
    }
  }
  await compareOrRefreshGolden(join(expected, 'materials.expected.json'), JSON.stringify(results, null, 2), webSnapshotMode())
  await compareOrRefreshGolden(join(expected, 'modal-masks.expected.json'), JSON.stringify(masks, null, 2), webSnapshotMode())

  const ungrouped = page.getByText('Ungrouped', { exact: true })
  const group = ungrouped.locator('xpath=ancestor::*[@aria-expanded][1]')
  await group.waitFor()
  if (await group.getAttribute('aria-expanded') !== 'true') await ungrouped.click()
  const action = page.locator('button[aria-label^="Session actions for "]').first()
  await action.locator('xpath=ancestor::*[@role="treeitem"][1]').hover()
  await action.click()
  const sessionMenu = page.getByRole('menu').filter({ has: page.getByRole('menuitem', { name: 'Rename', exact: true }) })
  await sessionMenu.waitFor()
  expect(await material(sessionMenu)).toEqual(results['darwin-dark'])
  await compareOrRefreshGolden(join(expected, 'session-menu.expected.md'),
    await captureStableAria(page, '[role="menu"]', scaffold.workspaceCwd), webSnapshotMode())
  await page.keyboard.press('Escape')
  await expect.poll(() => page.locator('[data-menu-backing]').count()).toBe(0)

  await action.locator('xpath=ancestor::*[@role="treeitem"][1]').click({ button: 'right' })
  await sessionMenu.waitFor()
  const popup = page.locator('[data-context-menu]')
  const stripes = await page.evaluateHandle(() => {
    const element = document.createElement('div')
    element.style.cssText = 'position:fixed;inset:0;z-index:1099;pointer-events:none;background:repeating-linear-gradient(90deg,#000 0 4px,#fff 4px 8px)'
    document.body.appendChild(element)
    return element
  })
  try {
    // Hide text while preserving layout so pixel contrast measures only the material.
    await popup.evaluate((node) => {
      for (const child of node.children) {
        if (child instanceof HTMLElement && child.getAttribute('aria-hidden') !== 'true') child.style.visibility = 'hidden'
      }
    })
    const box = (await popup.boundingBox())!
    const clip = { x: Math.floor(box.x + box.width / 2 - 32), y: Math.floor(box.y + box.height / 2 - 16), width: 64, height: 32 }
    for (const phase of ['enter', 'dismiss', 'replace']) {
      await popup.evaluate((node, phase) => {
        node.removeAttribute('data-menu-phase')
        void (node as HTMLElement).offsetWidth
        node.setAttribute('data-menu-phase', phase)
        for (const animation of node.getAnimations({ subtree: true })) {
          animation.pause()
          animation.currentTime = Number(animation.effect!.getComputedTiming().duration) / 2
        }
      }, phase)
      const stats = await sharp(await page.screenshot({ clip })).stats()
      // During a fade the unpainted fraction exposes stripes; a working blur still
      // removes substantially more contrast than opacity without backdrop sampling.
      expect(stats.channels[0]!.stdev, phase).toBeLessThan(90)
    }
    await popup.evaluate((node) => {
      node.setAttribute('data-menu-phase', 'enter')
      for (const animation of node.getAnimations({ subtree: true })) animation.finish()
    })
    const settled = await sharp(await page.screenshot({ clip })).stats()
    expect(settled.channels[0]!.stdev).toBeLessThan(3)
    await popup.evaluate((node) => {
      node.style.opacity = '0.999'
      // The negative control measures backdrop isolation independently of the theme's fill alpha.
      const material = node.querySelector<HTMLElement>(':scope > [aria-hidden="true"]')!
      material.style.backgroundColor = 'transparent'
    })
    const isolated = await sharp(await page.screenshot({ clip })).stats()
    expect(isolated.channels[0]!.stdev).toBeGreaterThan(90)
  } finally {
    await stripes.evaluate((node) => { node.remove() })
    await stripes.dispose()
    await page.keyboard.press('Escape')
  }
})
