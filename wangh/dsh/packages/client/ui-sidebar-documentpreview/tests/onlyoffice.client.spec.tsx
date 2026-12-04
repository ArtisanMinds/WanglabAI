// @vitest-environment jsdom
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { act, cleanup, render, screen } from '@testing-library/react'
import { makeTranslate } from '@deepseek-ai/dsh-client-test-runtime'
import type { SessionId } from '@deepseek-ai/dsh-session/types'
import { onlyOfficeEditor, onlyOfficePath, OfficeEditorError, type OfficeEditorEvents } from '../src/client/office/onlyoffice.ts'
import { OnlyOfficeBody, type OnlyOfficeBodyProps } from '../src/client/office/OnlyOfficeBody.tsx'
import { en } from '../src/client/office/locales.ts'

const t = makeTranslate(en)
const file = { path: '/workspace/notes.docx', sessionId: 'session-a' as SessionId }
const configuration = {
  documentServerUrl: '/onlyoffice', version: 'native-file-v1',
  statusUrl: '/api/v1/wanglab/dsh/chats/chat-a/_wangh/workspace/office/status/document-key',
  config: { token: 'signed-editor-token', document: { key: 'document-key', title: 'notes.docx' }, editorConfig: { mode: 'edit' } },
}

beforeEach(() => {
  const base = document.createElement('base')
  base.href = 'http://localhost:3000/api/v1/wanglab/dsh/chats/chat-a/'
  document.head.append(base)
  vi.stubGlobal('__DSH_EMBEDDED__', true)
  vi.stubGlobal('__DSH_STORAGE_NAMESPACE__', 'account-a')
})
afterEach(() => {
  cleanup()
  document.head.querySelectorAll('base, script[data-onlyoffice-api]').forEach(element => { element.remove() })
  vi.unstubAllGlobals()
})

function callbacks(): OfficeEditorEvents {
  return { ready: vi.fn(), failed: vi.fn() }
}

async function apiFixture() {
  const destroy = vi.fn()
  const create = vi.fn(function (_id: string, _config: Record<string, unknown>) { return { destroyEditor: destroy } })
  const install = async (): Promise<void> => {
    await vi.waitFor(() => { expect(document.querySelector('script[data-onlyoffice-api]')).not.toBeNull() })
    const script = document.querySelector<HTMLScriptElement>('script[data-onlyoffice-api]')!
    expect(script.src).toBe('http://localhost:3000/onlyoffice/web-apps/apps/api/documents/api.js')
    vi.stubGlobal('DocsAPI', { DocEditor: create })
    script.dispatchEvent(new Event('load'))
  }
  return { create, destroy, install }
}

it('loads the standard API once, preserves signed configuration and destroys each editor on tab close', async () => {
  const fetch = vi.fn().mockImplementation(() => Promise.resolve(new Response(JSON.stringify(configuration))))
  vi.stubGlobal('fetch', fetch)
  const api = await apiFixture()
  const first = new AbortController(), second = new AbortController()
  const firstHost = document.createElement('div'), secondHost = document.createElement('div')
  const firstEvents = callbacks(), secondEvents = callbacks()
  const mount = onlyOfficeEditor(t).mountOfficeEditor!
  const loading = [mount(firstHost, file, first.signal, firstEvents), mount(secondHost, file, second.signal, secondEvents)]
  await api.install()
  await Promise.all(loading)
  expect(fetch).toHaveBeenCalledTimes(2)
  expect(fetch.mock.calls[0]![0].href).toBe('http://localhost:3000/api/v1/wanglab/dsh/chats/chat-a/_wangh/workspace/office/config')
  expect(JSON.parse(fetch.mock.calls[0]![1].body)).toEqual({ path: file.path, sessionId: file.sessionId, mode: 'edit' })
  expect(document.querySelectorAll('script[data-onlyoffice-api]')).toHaveLength(1)
  expect(api.create).toHaveBeenCalledTimes(2)
  const args = api.create.mock.calls[0]![1] as { token: string; width: string; height: string; events: { onDocumentReady: () => void; onError: () => void } }
  expect(args.token).toBe(configuration.config.token)
  expect(args.width).toBe('100%')
  expect(args.height).toBe('100%')
  args.events.onDocumentReady()
  expect(firstEvents.ready).toHaveBeenCalledWith('native-file-v1')
  first.abort()
  expect(api.destroy).toHaveBeenCalledOnce()
  expect(firstHost.childElementCount).toBe(0)
  args.events.onDocumentReady()
  args.events.onError()
  expect(firstEvents.ready).toHaveBeenCalledOnce()
  expect(firstEvents.failed).not.toHaveBeenCalled()
  second.abort()
  expect(api.destroy).toHaveBeenCalledTimes(2)
})

it('requests view mode for historical surfaces and keeps other hosts and legacy formats on their original path', async () => {
  vi.stubGlobal('__DSH_READ_ONLY__', true)
  const fetch = vi.fn().mockResolvedValue(new Response(JSON.stringify({ ...configuration, config: { ...configuration.config, editorConfig: { mode: 'view' } } })))
  vi.stubGlobal('fetch', fetch)
  const api = await apiFixture()
  const controller = new AbortController()
  const loading = onlyOfficeEditor(t).mountOfficeEditor!(document.createElement('div'), file, controller.signal, callbacks())
  await api.install()
  await loading
  expect(JSON.parse(fetch.mock.calls[0]![1].body).mode).toBe('view')
  expect(api.create.mock.calls[0]![1].editorConfig).toEqual({ mode: 'view' })
  controller.abort()
  vi.stubGlobal('__DSH_EMBEDDED__', false)
  expect(onlyOfficeEditor(t)).toEqual({})
  expect(['notes.docx', 'slides.PPTX'].every(onlyOfficePath)).toBe(true)
  expect(['notes.doc', 'slides.ppt', 'data.xlsx', 'notes.docx.zip'].some(onlyOfficePath)).toBe(false)
})

it('does not mount late configurations after close or request another chat after account changes', async () => {
  const deferred = Promise.withResolvers<Response>()
  const fetch = vi.fn().mockReturnValue(deferred.promise)
  vi.stubGlobal('fetch', fetch)
  const mount = onlyOfficeEditor(t).mountOfficeEditor!
  const controller = new AbortController()
  const pending = mount(document.createElement('div'), file, controller.signal, callbacks())
  controller.abort()
  deferred.resolve(new Response(JSON.stringify(configuration)))
  await expect(pending).rejects.toThrow()
  expect(document.querySelector('script[data-onlyoffice-api]')).toBeNull()
  vi.stubGlobal('__DSH_STORAGE_NAMESPACE__', 'account-b')
  await expect(mount(document.createElement('div'), file, new AbortController().signal, callbacks())).rejects.toThrow(en.editorFailed)
  expect(fetch).toHaveBeenCalledOnce()
})

it.each([[503, 'editorUnavailable'], [403, 'editorDenied'], [409, 'editorConflict'], [500, 'editorFailed']] as const)(
  'reports HTTP %s without exposing internal response details', async (status, key) => {
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(new Response('private server detail', { status })))
    await expect(onlyOfficeEditor(t).mountOfficeEditor!(document.createElement('div'), file, new AbortController().signal, callbacks())).rejects.toThrow(en[key])
    expect(document.querySelector('script[data-onlyoffice-api]')).toBeNull()
  },
)

it('removes a failed API script so Retry can load the real API', async () => {
  vi.stubGlobal('fetch', vi.fn().mockImplementation(() => Promise.resolve(new Response(JSON.stringify(configuration)))))
  const mount = onlyOfficeEditor(t).mountOfficeEditor!
  const loading = mount(document.createElement('div'), file, new AbortController().signal, callbacks())
  const rejected = expect(loading).rejects.toThrow('Office editor API could not be loaded')
  await vi.waitFor(() => { expect(document.querySelector('script[data-onlyoffice-api]')).not.toBeNull() })
  document.querySelector('script[data-onlyoffice-api]')!.dispatchEvent(new Event('error'))
  await rejected
  expect(document.querySelector('script[data-onlyoffice-api]')).toBeNull()
  const api = await apiFixture()
  const controller = new AbortController()
  const retried = mount(document.createElement('div'), file, controller.signal, callbacks())
  await api.install()
  await retried
  controller.abort()
  expect(api.destroy).toHaveBeenCalledOnce()
})

it('reports callback saves and conflicts without destroying the active document', async () => {
  let status = { status: 'saved', version: 'native-file-v2' }
  const fetch = vi.fn().mockImplementation((url: URL) => Promise.resolve(new Response(JSON.stringify(
    url.pathname.includes('/office/status/') ? status : configuration,
  ))))
  vi.stubGlobal('fetch', fetch)
  const api = await apiFixture()
  const controller = new AbortController()
  const events = { ...callbacks(), saved: vi.fn(), notice: vi.fn() }
  const loading = onlyOfficeEditor(t).mountOfficeEditor!(document.createElement('div'), file, controller.signal, events)
  await api.install()
  await loading
  const editorEvents = api.create.mock.calls[0]![1].events as { onDocumentStateChange: (event: { data: boolean }) => void }
  editorEvents.onDocumentStateChange({ data: false })
  await vi.waitFor(() => { expect(events.saved).toHaveBeenCalledWith('native-file-v2') })
  expect(events.notice).toHaveBeenLastCalledWith(undefined)
  status = { status: 'conflict', version: 'native-file-v2' }
  editorEvents.onDocumentStateChange({ data: false })
  await vi.waitFor(() => { expect(events.notice).toHaveBeenLastCalledWith(en.editorConflict) })
  expect(api.destroy).not.toHaveBeenCalled()
  expect(api.create).toHaveBeenCalledOnce()
  controller.abort()
  expect(api.destroy).toHaveBeenCalledOnce()
})

function bodyProps(mount: OnlyOfficeBodyProps['mountOfficeEditor'], tabSignal: AbortSignal): OnlyOfficeBodyProps {
  return {
    resourceAddress: 'dsh-resource://file/session/session-a/%2Fworkspace%2Fnotes.docx',
    content: { kind: 'renderer', revision: 1, loaded: vi.fn(), failed: vi.fn(), reload: vi.fn() },
    wrap: false, addResource: vi.fn(), setResources: vi.fn(), scrollportRef: vi.fn(), t,
    useTabInfo: () => ({ tab: { signal: tabSignal } }), mountOfficeEditor: mount,
  } as OnlyOfficeBodyProps
}

it('keeps one editor while hidden, replaces it on explicit reload and aborts on unmount', async () => {
  const signals: AbortSignal[] = []
  const events: OfficeEditorEvents[] = []
  const mount = vi.fn<OnlyOfficeBodyProps['mountOfficeEditor']>(async (_host, _file, signal, event) => { signals.push(signal); events.push(event) })
  const tab = new AbortController()
  const props = bodyProps(mount, tab.signal)
  const view = render(<OnlyOfficeBody {...props} />)
  await act(async () => { events[0]!.ready('native-file-v1') })
  expect(view.container.querySelector('[data-office-editor-state="ready"]')).not.toBeNull()
  await act(async () => { events[0]!.failed(en.editorFailed) })
  expect(view.container.querySelector('[data-office-editor-state="ready"]')).not.toBeNull()
  expect(screen.getByRole('alert').textContent).toContain(en.editorFailed)
  view.rerender(<OnlyOfficeBody {...props} wrap />)
  expect(mount).toHaveBeenCalledOnce()
  view.rerender(<OnlyOfficeBody {...props} content={{ ...props.content, kind: 'renderer', revision: 2, loaded: vi.fn(), failed: vi.fn(), reload: vi.fn() }} />)
  expect(signals[0]!.aborted).toBe(true)
  expect(mount).toHaveBeenCalledTimes(2)
  view.unmount()
  expect(signals[1]!.aborted).toBe(true)
})

it('shows actionable localized configuration failures and stops late editor callbacks', async () => {
  const props = bodyProps(vi.fn().mockRejectedValue(new OfficeEditorError(en.editorUnavailable)), new AbortController().signal)
  render(<OnlyOfficeBody {...props} />)
  expect(await screen.findByRole('alert')).toHaveProperty('textContent', expect.stringContaining(en.editorUnavailable))
  expect(screen.getByRole('button', { name: en.retry })).toBeDefined()
})
