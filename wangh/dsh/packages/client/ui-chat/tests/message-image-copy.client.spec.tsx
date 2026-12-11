// @vitest-environment jsdom
import { afterEach, expect, it, vi } from 'vitest'
import { assistantClipboardHtml, assistantClipboardImage } from '../src/client/message-copy.ts'
import { writeClipboard } from '@deepseek-ai/dsh-client-ui-primitives/client'

afterEach(() => { vi.restoreAllMocks(); vi.unstubAllGlobals(); document.body.innerHTML = '' })

it('copies mounted image pixels as PNG without another fetch, preserving semantic HTML', async () => {
  document.body.innerHTML = '<div data-chat-flow><div data-assistant-seq="9"><div data-assistant-text><button><img src="/api/v1/files/image/content" alt="Cat"></button></div></div><button id="copy"></button></div>'
  const anchor = document.querySelector<HTMLElement>('#copy')!
  const img = document.querySelector('img')!
  Object.defineProperties(img, { complete: { value: true }, naturalWidth: { value: 1024 }, naturalHeight: { value: 1024 } })
  const drawImage = vi.fn()
  vi.spyOn(HTMLCanvasElement.prototype, 'getContext').mockReturnValue({ drawImage } as never)
  const png = new Blob(['pixels'], { type: 'image/png' })
  vi.spyOn(HTMLCanvasElement.prototype, 'toBlob').mockImplementation(callback => callback(png))
  const write = vi.fn().mockResolvedValue(undefined)
  Object.defineProperty(navigator, 'clipboard', { configurable: true, value: { write } })
  vi.stubGlobal('ClipboardItem', class { constructor(readonly data: Record<string, Blob>) {} })
  const fetch = vi.fn()
  vi.stubGlobal('fetch', fetch)
  const html = assistantClipboardHtml(anchor, 9)
  expect(html?.match(/<img/g)).toHaveLength(1)
  const blob = await assistantClipboardImage(anchor, 9)
  expect(await writeClipboard('Cat', html, blob)).toBe(true)
  expect(write.mock.calls[0]?.[0][0].data['image/png']).toBe(png)
  expect(drawImage).toHaveBeenCalledWith(img, 0, 0)
  expect(fetch).not.toHaveBeenCalled()
})

it('retains rich HTML if the host rejects image clipboard writes', async () => {
  const write = vi.fn().mockRejectedValueOnce(new Error('unsupported image')).mockResolvedValueOnce(undefined)
  Object.defineProperty(navigator, 'clipboard', { configurable: true, value: { write } })
  vi.stubGlobal('ClipboardItem', class { constructor(readonly data: Record<string, Blob>) {} })
  expect(await writeClipboard('Cat', '<img src="/image">', new Blob(['pixels'], { type: 'image/png' }))).toBe(true)
  expect(write).toHaveBeenCalledTimes(2)
  expect(write.mock.calls[1]?.[0][0].data['image/png']).toBeUndefined()
  expect(write.mock.calls[1]?.[0][0].data['text/html']).toBeInstanceOf(Blob)
})
