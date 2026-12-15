// @vitest-environment jsdom
/** The shared host reader receives immutable document bytes and reports tab-local progress. */
import { afterEach, describe, expect, it, vi } from 'vitest'
import { act, cleanup, render } from '@testing-library/react'
import type { TabId } from '@deepseek-ai/dsh-client-ui-dockkit/client'
import { HostPdfBody } from '../src/client/pdf/HostPdfBody.tsx'
import type { PdfBodyProps } from '../src/client/pdf/pdf.tsx'

afterEach(cleanup)

function fixture() {
  const controller = new AbortController()
  const page = vi.fn()
  const data = new Uint8Array([37, 80, 68, 70])
  // Framework seats not consumed by this body are intentionally absent.
  const props = {
    resourceAddress: 'dsh-resource://fixture/report.pdf',
    content: { kind: 'bytes', data },
    useTabInfo: () => ({ tab: { id: 'fixture' as TabId, signal: controller.signal } }),
    useStore: () => ({ page: 2 }),
    actions: { page },
    retainTab: vi.fn(),
    t: () => 'PDF',
  } as PdfBodyProps
  return { controller, page, data, props }
}

function message(frame: HTMLIFrameElement, data: Record<string, unknown>, source = frame.contentWindow) {
  const channel = new URL(frame.src).searchParams.get('channel')
  window.dispatchEvent(new MessageEvent('message', { origin: window.location.origin,
    source, data: { channel, ...data } }))
}

describe('host PDF reader', () => {
  it('hands bytes to the same-origin reader only after its ready message', async () => {
    const h = fixture()
    const view = render(<HostPdfBody {...h.props} />)
    const frame = view.container.querySelector('iframe')!
    const post = vi.spyOn(frame.contentWindow!, 'postMessage')
    expect(frame.hidden).toBe(true)
    expect(view.getByRole('status')).toBeDefined()
    await act(async () => { message(frame, { type: 'wangh:pdf:ready', channel: 'other' }) })
    expect(frame.hidden).toBe(true)
    expect(post).not.toHaveBeenCalled()
    await act(async () => { message(frame, { type: 'wangh:pdf:ready' }) })
    expect(frame.hidden).toBe(false)
    expect(view.queryByRole('status')).toBeNull()
    expect(post).toHaveBeenCalledWith(expect.objectContaining({ type: 'wangh:pdf:open',
      data: h.data, documentId: h.props.resourceAddress, page: 2 }), window.location.origin)
    expect(h.data.byteLength).toBe(4)
  })
  it('does not accept progress from other frames or documents', async () => {
    const h = fixture()
    const view = render(<HostPdfBody {...h.props} />)
    const frame = view.container.querySelector('iframe')!
    await act(async () => {
      message(frame, { type: 'wangh:pdf:page', documentId: h.props.resourceAddress, page: 3 }, window)
      message(frame, { type: 'wangh:pdf:page', documentId: 'other.pdf', page: 3 })
      message(frame, { type: 'wangh:pdf:page', documentId: h.props.resourceAddress, page: -1 })
    })
    expect(h.page).not.toHaveBeenCalled()
    await act(async () => { message(frame, { type: 'wangh:pdf:page', documentId: h.props.resourceAddress, page: 3 }) })
    expect(h.page).toHaveBeenCalledWith('fixture', 3)
    h.controller.abort()
    await act(async () => { message(frame, { type: 'wangh:pdf:page', documentId: h.props.resourceAddress, page: 4 }) })
    expect(h.page).toHaveBeenCalledTimes(1)
  })
})
