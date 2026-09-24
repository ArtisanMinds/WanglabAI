// Keyless assembled Web coverage for compact sent references and uploaded-file
// cards. The WangH upload endpoint is external to the DSH Loader; its stand-in
// keeps multipart bytes outside the workspace used by the real viewer.
import type { Browser, Page } from 'playwright'
import { stat } from 'node:fs/promises'
import { join } from 'node:path'
import { fileURLToPath } from 'node:url'
import { chromium } from 'playwright'
import { afterAll, beforeAll, describe, expect, it, onTestFailed } from 'vitest'
import { createAssistantMessage, createUserMessage } from '@deepseek-ai/dsh-llm'
import { SESSION_FORMAT_VERSION, Session, SessionId } from '@deepseek-ai/dsh-session'
import type {} from '@deepseek-ai/dsh-session-title'
import {
  captureStableAria, compareOrRefreshGolden, launchWebScaffold, seedSession, watchConsole,
  webSnapshotMode, type WebScaffold,
} from './scaffold.ts'
import { newEnglishPage, saveFailureShot } from './support.ts'

const MODE = webSnapshotMode()
const SEED_ID = 'file-attachments-web-e2e'
const LONG_NAME = 'Phase-Aware_Switching_Control_for_Magnetically_Actuated_Microrobots_in_Narrow_Vessels.pdf'
const RAIL_SELECTOR = '[role="group"][aria-label="Pending attachments"]'
const RAIL_EXPECTED = fileURLToPath(new URL('./snapshots/file-attachments/rail.expected.md', import.meta.url))
const SENT_EXPECTED = fileURLToPath(new URL('./snapshots/file-attachments/sent.expected.md', import.meta.url))
const HTML = '<!doctype html><html><body><h1>Uploaded report preview</h1></body></html>'

/** One settled turn retaining the full canonical file reference in its log. */
function attachmentFixture(): string {
  const session = Session.create(SessionId('file-attachments-source'))
  session.append('turn/start', { turn: 1 })
  const user = session.append('user/message', createUserMessage({
    content: [{ type: 'text', text: `@"{{cwd}}/${LONG_NAME}"\nSummarize this paper.` }],
    source: { kind: 'user' },
  }), { surfaceOp: 'append' })
  session.append('session/title', {
    title: 'File attachments', messageSeqs: [user.seq], source: { kind: 'fallback' },
  })
  session.append('step/start', { turn: 1, step: 1 })
  session.append('assistant/message', {
    turn: 1, step: 1,
    message: createAssistantMessage({
      content: [{ type: 'text', text: 'Attachment review complete.' }],
      source: { provider: 'deepseek-official', model: 'deepseek-v4-flash' },
    }),
  }, { surfaceOp: 'append' })
  session.append('step/end', { turn: 1, step: 1 })
  session.append('turn/end', { turn: 1, reason: { kind: 'completed' } })
  return [
    JSON.stringify({
      type: 'session', version: SESSION_FORMAT_VERSION,
      id: '{{sessionId}}', createdAt: 0, cwd: '{{cwd}}',
    }),
    ...session.events.map(event => JSON.stringify(event)),
    '',
  ].join('\n')
}

/** Dispatch the browser's plain-text paste gesture at the current selection. */
async function paste(page: Page, text: string): Promise<void> {
  await page.evaluate(value => navigator.clipboard.writeText(value), text)
  await page.locator('[data-composer-card] textarea').focus()
  await page.keyboard.press('ControlOrMeta+V')
}

/** Send the same per-user preference message as the outer General settings panel. */
async function preferences(page: Page, enabled: boolean, limit: number): Promise<void> {
  await page.evaluate(async ({ enabled, limit }) => {
    window.postMessage({ type: 'wangh:dsh:preferences', largeTextAsFile: enabled, pastedTextCharacterLimit: limit }, location.origin)
    await new Promise<void>((resolve) => { requestAnimationFrame(() => { requestAnimationFrame(() => { resolve() }) }) })
  }, { enabled, limit })
}

describe.skipIf(MODE === 'record')('web e2e: uploaded file cards', () => {
  let scaffold: WebScaffold
  let browser: Browser
  let page: Page
  let tripwire: ReturnType<typeof watchConsole>
  const staged = new Map<string, { name: string; type: string; bytes: Uint8Array }>()
  let stagedSerial = 0

  beforeAll(async () => {
    scaffold = await launchWebScaffold()
    await seedSession(scaffold, attachmentFixture(), SEED_ID)
    browser = await chromium.launch()
    page = await newEnglishPage(browser)
    await page.context().grantPermissions(['clipboard-read', 'clipboard-write'])
    tripwire = watchConsole(page)
    await page.addInitScript((workspace) => {
      Object.assign(window, {
        __DSH_EMBEDDED__: true,
        __DSH_BASE_PATH__: '/',
        __DSH_SESSION_ID__: workspace.sessionId,
        __DSH_WORKSPACE_ROOT__: workspace.root,
        __WANGH_WORKSPACE__: workspace,
      })
    }, {
      projectId: null, root: scaffold.workspaceCwd, label: 'Attachment workspace',
      locked: true, chatPath: `/c/${SEED_ID}`, folderId: null, sessionId: SEED_ID, folders: [],
    })
    await page.route('**/_wangh/billing', route => route.fulfill({ json: { state: 'empty' } }))
    await page.route('**/api/v1/wanglab/dsh/attachments**', async (route) => {
      const request = route.request()
      const parts = new URL(request.url()).pathname.split('/').slice(6)
      const attachmentId = parts[0]
      if (attachmentId !== undefined) {
        const entry = staged.get(attachmentId)
        if (entry === undefined) {
          await route.fulfill({ status: 404 })
          return
        }
        if (request.method() === 'DELETE') {
          staged.delete(attachmentId)
          await route.fulfill({ json: { removed: true } })
          return
        }
        if (parts[1] === 'content') {
          await route.fulfill({ contentType: entry.type, body: Buffer.from(entry.bytes) })
          return
        }
        expect(parts[1]).toBe('preview')
        await route.fulfill({ json: {
          path: entry.name, mediaType: entry.type, encoding: 'utf8',
          content: new TextDecoder().decode(entry.bytes), size: entry.bytes.length,
        } })
        return
      }
      const form = await new Request(request.url(), {
        method: 'POST', headers: request.headers(), body: new Uint8Array(request.postDataBuffer()!),
      }).formData()
      const file = form.get('file')
      if (!(file instanceof File)) throw new Error('Upload request did not contain a file')
      const id = `attachment-${String(++stagedSerial)}`
      staged.set(id, { name: file.name, type: file.type, bytes: new Uint8Array(await file.arrayBuffer()) })
      await route.fulfill({ json: { id, name: file.name, size: file.size } })
    })
    await page.goto(scaffold.baseUrl, { waitUntil: 'load' })
    await page.getByText('Attachment review complete.', { exact: true }).waitFor({ timeout: 30_000 })
  }, 120_000)

  afterAll(async () => {
    await browser?.close()
    await scaffold?.close()
  })

  it('fits a long sent filename at desktop and phone widths', async () => {
    onTestFailed(() => saveFailureShot(page, 'web-e2e-file-attachment-reference'))
    const reference = page.locator('[data-ref-chip="file"]')
    expect(await reference.innerText()).toBe(LONG_NAME)
    expect(await reference.getAttribute('title')).toBe(join(scaffold.workspaceCwd, LONG_NAME))
    for (const width of [1440, 900, 390]) {
      await page.setViewportSize({ width, height: 900 })
      await expect.poll(() => reference.evaluate((element) => {
        const rect = element.getBoundingClientRect()
        const parent = element.parentElement!.getBoundingClientRect()
        const label = element.querySelector('span')!
        return rect.left >= parent.left && rect.right <= parent.right
          && getComputedStyle(label).textOverflow === 'ellipsis'
          && document.documentElement.scrollWidth <= window.innerWidth
      })).toBe(true)
    }
    await compareOrRefreshGolden(SENT_EXPECTED,
      await captureStableAria(page, '[data-ref-chip="file"]', scaffold.workspaceCwd), MODE)
  })

  it('previews cached files, retains the draft across reload, and removes only the selected cache entry', async () => {
    onTestFailed(() => saveFailureShot(page, 'web-e2e-file-attachment-cards'))
    await page.setViewportSize({ width: 1440, height: 900 })
    const composer = page.locator('[data-composer-card]')
    const textarea = composer.locator('textarea')
    await textarea.fill('Draft preserved with attachments.')
    await composer.locator('input[type="file"]').setInputFiles([
      { name: LONG_NAME, mimeType: 'application/pdf', buffer: Buffer.from('PDF attachment bytes') },
      { name: 'report.html', mimeType: 'text/html', buffer: Buffer.from(HTML) },
      { name: 'README', mimeType: 'text/plain', buffer: Buffer.from('Extensionless preview content\n') },
    ])
    await expect.poll(() => page.locator('[data-attachment-kind="file"]').count()).toBe(3)
    await expect(stat(join(scaffold.workspaceCwd, LONG_NAME))).rejects.toMatchObject({ code: 'ENOENT' })
    expect(staged.size).toBe(3)
    expect(await textarea.inputValue()).toBe('Draft preserved with attachments.')
    expect(await page.locator('[data-attachment-kind="file"]').first().getAttribute('data-file-type')).toBe('PDF')
    await compareOrRefreshGolden(RAIL_EXPECTED,
      await captureStableAria(page, RAIL_SELECTOR, scaffold.workspaceCwd), MODE)

    await page.getByRole('button', { name: 'Preview report.html', exact: true }).click()
    const files = page.locator('[data-workspace-file-panel]')
    await page.frameLocator('[data-workspace-file-panel] iframe')
      .getByRole('heading', { name: 'Uploaded report preview' }).waitFor()
    expect(await files.locator('iframe').getAttribute('sandbox')).toBe('allow-scripts allow-downloads')
    expect(await page.locator('[data-attachment-kind="file"]').count()).toBe(3)
    await page.getByRole('button', { name: 'Close details', exact: true }).click()
    await files.waitFor({ state: 'detached' })

    await page.getByRole('button', { name: `Remove ${LONG_NAME}`, exact: true }).click()
    expect(await page.locator('[data-attachment-kind="file"]').count()).toBe(2)
    await expect.poll(() => staged.size).toBe(2)
    expect([...staged.values()].some(file => file.name === LONG_NAME)).toBe(false)
    await page.reload({ waitUntil: 'load' })
    await expect.poll(() => page.locator('[data-attachment-kind="file"]').count(), { timeout: 15_000 }).toBe(2)
    expect(await textarea.inputValue()).toBe('Draft preserved with attachments.')
    await page.getByRole('button', { name: 'Preview README', exact: true }).click()
    await files.getByText('Extensionless preview content', { exact: true }).waitFor()
    await page.getByRole('button', { name: 'Close details', exact: true }).click()
    await files.waitFor({ state: 'detached' })
    for (const width of [900, 390]) {
      await page.setViewportSize({ width, height: 900 })
      await expect.poll(() => page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true)
      await expect.poll(() => page.locator(RAIL_SELECTOR).evaluate((rail) => {
        const card = rail.querySelector('[data-attachment-kind="file"]')!
        return card.getBoundingClientRect().width <= rail.getBoundingClientRect().width
      })).toBe(true)
    }
    expect(tripwire.pageErrors).toEqual([])
    expect(tripwire.warnings).toEqual([])
  }, 90_000)

  it('applies live preferences and restores pasted text through the in-card action', async () => {
    await page.setViewportSize({ width: 1440, height: 900 })
    const text = 'First line of notes\nSecond line of notes\nThird line of notes'
    const initialFiles = staged.size
    const input = page.locator('[data-composer-card] textarea:enabled')
    await input.waitFor({ timeout: 30_000 })
    await input.fill('')
    await preferences(page, false, 8)
    await paste(page, text)
    expect(await input.inputValue()).toBe(text)
    expect(staged.size).toBe(initialFiles)

    await input.fill('')
    await preferences(page, true, text.length)
    await paste(page, text)
    expect(await input.inputValue()).toBe(text)
    expect(staged.size).toBe(initialFiles)

    await input.fill('Before after')
    await input.evaluate((element) => { (element as HTMLTextAreaElement).setSelectionRange(7, 7) })
    await preferences(page, true, 8)
    await paste(page, text)
    const anchor = page.locator(RAIL_SELECTOR).getByRole('button', { name: 'Preview Pasted text', exact: true })
    await anchor.waitFor()
    expect(staged.size).toBe(initialFiles + 1)
    expect(await input.inputValue()).toBe('Before after')
    const restore = page.getByRole('button', { name: 'Paste as text', exact: true, includeHidden: true })
    await restore.waitFor({ state: 'attached' })
    expect(await restore.isVisible()).toBe(false)
    await anchor.hover()
    await restore.waitFor({ state: 'visible' })
    expect(await anchor.getAttribute('title')).toBeNull()
    const surface = await restore.evaluate(element => ({
      cardText: element.parentElement?.textContent?.replace(/\s+/g, ' ').trim(),
      actionInsideRail: element.closest('[role="group"]') !== null,
    }))
    expect(surface).toEqual({ actionInsideRail: true, cardText: 'Pasted text3 linesPaste as text' })
    await restore.click()
    await anchor.waitFor({ state: 'detached' })
    expect(await input.inputValue()).toBe(`Before ${text}after`)
    await page.waitForFunction(() => document.activeElement?.tagName === 'TEXTAREA')
    await expect.poll(() => staged.size).toBe(initialFiles)
    expect(tripwire.pageErrors).toEqual([])
  }, 60_000)
})
