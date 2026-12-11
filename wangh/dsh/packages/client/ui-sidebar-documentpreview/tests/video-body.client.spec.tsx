// @vitest-environment jsdom
/** Native video ownership, revision cancellation, codec failures, and shared-owner loading. */
import { act, cleanup, fireEvent, render, screen } from '@testing-library/react'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { makeTranslate } from '@deepseek-ai/dsh-client-test-runtime'
import type { OwnerOf } from '@deepseek-ai/dsh-client-ui-slots/client'
import { VideoBody, type VideoBodyProps } from '../src/client/video/VideoBody.tsx'
import { videoBodyDefinition } from '../src/client/video/index.ts'
import type { LoadVideoSource, VideoSource } from '../src/client/video/source.ts'
import { en } from '../src/client/video/locales.ts'
import { TextPreview, type TextPreviewProps } from '../src/client/TextPreview.tsx'
import { harness, TAB_ID, settle } from './fixtures.client.ts'

const url = 'https://preview.invalid/api/file?path=%2Fworkspace%2Fvideo.mp4'
const pause = vi.fn<() => void>()
const mediaLoad = vi.fn<() => void>()
beforeEach(() => {
  pause.mockClear()
  mediaLoad.mockClear()
  vi.spyOn(HTMLMediaElement.prototype, 'pause').mockImplementation(pause)
  vi.spyOn(HTMLMediaElement.prototype, 'load').mockImplementation(mediaLoad)
  vi.stubGlobal('ResizeObserver', class { observe() {} disconnect() {} })
})
afterEach(() => { cleanup(); vi.restoreAllMocks(); vi.unstubAllGlobals() })

function setup() {
  const h = harness()
  const definition = { ...videoBodyDefinition(() => 'Video'), extensions: ['md'], binaryExtensions: ['md'] }
  const loadSource = vi.fn<LoadVideoSource>().mockResolvedValue({ url, version: 'v1' })
  let visible = true
  const originalProps = h.props
  const props = (): TextPreviewProps => {
    const p = originalProps()
    const useTabInfo: TextPreviewProps['useTabInfo'] = () => {
      const info = p.useTabInfo()
      return { ...info, tab: { ...info.tab, visible } }
    }
    return { ...p, useTabInfo }
  }
  const renderSlot: TextPreviewProps['renderSlot'] = (name: string, input: unknown, options?: { hookContext?: unknown }) => {
    if (name !== 'sidebar.right.tab.document') return null
    const owner = input as OwnerOf<'sidebar.right.tab.document'>
    return <VideoBody {...{ ...owner, useTabInfo: options?.hookContext, loadSource, t: makeTranslate(en) } as VideoBodyProps} />
  }
  function View() {
    return <TextPreview {...props()} renderSlot={renderSlot} useDocumentPreviews={selector => selector([definition])} />
  }
  return { h, loadSource, View, hide: () => { visible = false }, show: () => { visible = true } }
}

async function video(): Promise<HTMLVideoElement> {
  return await screen.findByLabelText(/Video preview:/) as HTMLVideoElement
}

it('streams metadata with native controls and reports the displayed version only after loadedmetadata', async () => {
  const h = setup()
  render(<h.View />)
  const player = await video()
  expect(player.src).toBe(url)
  expect(player.controls).toBe(true)
  expect(player.preload).toBe('metadata')
  expect(player.playsInline).toBe(true)
  expect(h.h.instance.getSnapshot().byTab[TAB_ID]?.loading).toBe(true)
  fireEvent.loadedMetadata(player)
  expect(h.h.instance.getSnapshot().byTab[TAB_ID]?.version).toBe('v1')
  expect(h.h.instance.getSnapshot().byTab[TAB_ID]?.loading).toBe(false)
  expect(h.h.read).not.toHaveBeenCalled()
  expect(h.h.bytes).not.toHaveBeenCalled()
  expect(h.h.instance.getSnapshot().byTab[TAB_ID]?.complete).toBeUndefined()
})

it('shows the actual server size rejection and retries through a new owner revision', async () => {
  const h = setup()
  h.loadSource.mockResolvedValueOnce({ failure: 'tooLarge' })
  render(<h.View />)
  expect(await screen.findByText(en.tooLarge)).toBeTruthy()
  expect(h.h.instance.getSnapshot().byTab[TAB_ID]?.loading).toBe(false)
  fireEvent.click(screen.getByRole('button', { name: en.retry }))
  expect((await video()).src).toBe(url)
  expect(h.loadSource).toHaveBeenCalledTimes(2)
})

it.each([[2, 'network'], [3, 'decode'], [4, 'unsupported']] as const)('explains native media error %s as %s', async (code, key) => {
  const h = setup()
  render(<h.View />)
  const player = await video()
  Object.defineProperty(player, 'error', { configurable: true, value: { code } })
  fireEvent.error(player)
  expect(screen.getByText(en[key])).toBeTruthy()
  expect(player.hasAttribute('src')).toBe(false)
  expect(h.h.instance.getSnapshot().byTab[TAB_ID]?.loading).toBe(false)
})

it('aborts a superseded source and ignores its late success', async () => {
  const h = setup()
  const pending = Promise.withResolvers<VideoSource>()
  h.loadSource.mockReturnValueOnce(pending.promise).mockResolvedValueOnce({ url: `${url}&revision=2`, version: 'v2' })
  render(<h.View />)
  const signal = h.loadSource.mock.calls[0]![1]
  fireEvent.click(screen.getByRole('button', { name: 'reload' }))
  expect(signal.aborted).toBe(true)
  const player = await video()
  fireEvent.loadedMetadata(player)
  await act(async () => { pending.resolve({ url, version: 'old' }) })
  expect(player.src).toBe(`${url}&revision=2`)
  expect(h.h.instance.getSnapshot().byTab[TAB_ID]?.version).toBe('v2')
})

it.each(['hide', 'close', 'unmount'] as const)('pauses and releases the native source on %s', async (transition) => {
  const h = setup()
  const mounted = render(<h.View />)
  const player = await video()
  if (transition === 'hide') { h.hide(); mounted.rerender(<h.View />) }
  else if (transition === 'close') act(() => { h.h.controller.abort() })
  else mounted.unmount()
  expect(player.hasAttribute('src')).toBe(false)
  expect(pause).toHaveBeenCalled()
  expect(mediaLoad).toHaveBeenCalled()
  expect(h.loadSource.mock.calls[0]![1].aborted).toBe(true)
  if (transition === 'hide') {
    const pending = Promise.withResolvers<VideoSource>()
    h.loadSource.mockReturnValueOnce(pending.promise)
    h.show(); mounted.rerender(<h.View />)
    expect(screen.queryByLabelText(/Video preview:/)).toBeNull()
    expect(player.hasAttribute('src')).toBe(false)
    await act(async () => { pending.resolve({ url, version: 'v1' }) })
    expect((await video()).src).toBe(url)
    expect(h.loadSource).toHaveBeenCalledTimes(2)
  }
})

it('waits while hidden and cancels a pending preflight when hidden before metadata arrives', async () => {
  const h = setup()
  h.hide()
  const mounted = render(<h.View />)
  expect(h.loadSource).not.toHaveBeenCalled()
  const pending = Promise.withResolvers<VideoSource>()
  h.loadSource.mockReturnValueOnce(pending.promise)
  h.show(); mounted.rerender(<h.View />)
  const signal = h.loadSource.mock.calls[0]![1]
  h.hide(); mounted.rerender(<h.View />)
  expect(signal.aborted).toBe(true)
  await act(async () => { pending.resolve({ url, version: 'late' }) })
  await settle()
  expect(screen.queryByLabelText(/Video preview:/)).toBeNull()
  expect(h.h.instance.getSnapshot().byTab[TAB_ID]?.version).toBeUndefined()
})
