// @vitest-environment jsdom
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { act, cleanup, render, screen } from '@testing-library/react'
import { makeTranslate } from '@deepseek-ai/dsh-client-test-runtime'
import type { SessionId } from '@deepseek-ai/dsh-session/types'
import { onlyOfficeEditor, onlyOfficePath, onlyOfficeWarmUp, OfficeEditorError, type OfficeEditorEvents } from '../src/client/office/onlyoffice.ts'
import { OnlyOfficeBody, type OnlyOfficeBodyProps } from '../src/client/office/OnlyOfficeBody.tsx'
import { en, zh } from '../src/client/office/locales.ts'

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
  vi.useRealTimers()
  cleanup()
  document.head.querySelectorAll('base, script[data-onlyoffice-api]').forEach(element => { element.remove() })
  vi.unstubAllGlobals()
})

function callbacks(): OfficeEditorEvents {
  return { ready: vi.fn(), failed: vi.fn() }
}

async function apiFixture() {
  const destroy = vi.fn()
  const downloadAs = vi.fn()
  const create = vi.fn(function (_id: string, _config: Record<string, unknown>) { return { destroyEditor: destroy, downloadAs } })
  const install = async (): Promise<void> => {
    await vi.waitFor(() => { expect(document.querySelector('script[data-onlyoffice-api]')).not.toBeNull() })
    const script = document.querySelector<HTMLScriptElement>('script[data-onlyoffice-api]')!
    expect(script.src).toBe('http://localhost:3000/onlyoffice/web-apps/apps/api/documents/api.js')
    vi.stubGlobal('DocsAPI', { DocEditor: create })
    script.dispatchEvent(new Event('load'))
  }
  return { create, destroy, install, downloadAs }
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
  expect(fetch).toHaveBeenCalledOnce()
  expect(fetch.mock.calls[0]![0].href).toBe('http://localhost:3000/api/v1/wanglab/dsh/chats/chat-a/_wangh/workspace/office/config')
  expect(JSON.parse(fetch.mock.calls[0]![1].body)).toEqual({ path: file.path, sessionId: file.sessionId, mode: 'edit', language: 'en' })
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

it('separates the deployed API from previously cached scripts and reloads it for a new deployment', async () => {
  const original = document.URL
  const old = document.createElement('script')
  old.src = 'http://localhost:3000/onlyoffice/web-apps/apps/api/documents/api.js'
  old.dataset.onlyofficeApi = old.src
  document.head.append(old)
  const stale = vi.fn()
  vi.stubGlobal('DocsAPI', { DocEditor: stale })
  vi.stubGlobal('fetch', vi.fn().mockImplementation(() => Promise.resolve(new Response(JSON.stringify(configuration)))))
  vi.stubGlobal('__DSH_ONLYOFFICE_PUBLIC_URL__', '/onlyoffice')
  try {
    for (const version of ['0.10.3', '0.10.3-next']) {
      window.history.replaceState(null, '', `/?v=${version}`)
      const controller = new AbortController()
      const create = vi.fn(function () { return { destroyEditor: vi.fn() } })
      const loading = onlyOfficeEditor(t).mountOfficeEditor!(document.createElement('div'), file, controller.signal, callbacks())
      const script = document.querySelector<HTMLScriptElement>(`script[data-onlyoffice-api$="?v=${version}"]`)!
      expect(script.src).toBe(`${old.src}?v=${version}`)
      expect(create).not.toHaveBeenCalled()
      expect(stale).not.toHaveBeenCalled()
      vi.stubGlobal('DocsAPI', { DocEditor: create })
      script.dispatchEvent(new Event('load'))
      await loading
      expect(create).toHaveBeenCalledOnce()
      controller.abort()
    }
    expect(document.querySelectorAll('script[data-onlyoffice-api]')).toHaveLength(3)
  } finally {
    window.history.replaceState(null, '', original)
  }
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
  expect(['notes.docx', 'slides.PPTX', 'notes.DOC', 'slides.ppt'].every(onlyOfficePath)).toBe(true)
  expect(['notes.odt', 'slides.pps', 'data.xlsx', 'notes.docx.zip'].some(onlyOfficePath)).toBe(false)
})

it('does not mount late configurations after close', async () => {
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
  expect(fetch).toHaveBeenCalledOnce()
})

it.each(['chat', 'account', 'workspace', 'mode'] as const)(
  'captures the current %s on each open and isolates pending requests from the previous scope', async change => {
    const firstConfig = Promise.withResolvers<Response>()
    const secondConfig = Promise.withResolvers<Response>()
    const fetch = vi.fn().mockReturnValueOnce(firstConfig.promise).mockReturnValueOnce(secondConfig.promise)
    vi.stubGlobal('fetch', fetch)
    const api = await apiFixture()
    const mount = onlyOfficeEditor(t).mountOfficeEditor!
    const first = new AbortController(), second = new AbortController()
    const firstEvents = callbacks(), secondEvents = callbacks()
    const firstHost = document.createElement('div'), secondHost = document.createElement('div')
    const abandoned = mount(firstHost, file, first.signal, firstEvents)
    if (change === 'chat') document.querySelector('base')!.href = 'http://localhost:3000/api/v1/wanglab/dsh/chats/new-chat/'
    else if (change === 'account') vi.stubGlobal('__DSH_STORAGE_NAMESPACE__', 'account-b')
    else if (change === 'workspace') vi.stubGlobal('__DSH_WORKSPACE_ROOT__', '/workspace/new-folder')
    else vi.stubGlobal('__DSH_READ_ONLY__', true)
    const opening = mount(secondHost, file, second.signal, secondEvents)
    expect(fetch).toHaveBeenCalledTimes(2)
    expect(fetch.mock.calls[0]![0].href).toContain('/chats/chat-a/')
    expect(fetch.mock.calls[1]![0].href).toContain(change === 'chat' ? '/chats/new-chat/' : '/chats/chat-a/')
    expect(JSON.parse(fetch.mock.calls[1]![1].body).mode).toBe(change === 'mode' ? 'view' : 'edit')
    firstConfig.resolve(new Response('old scope unavailable', { status: 403 }))
    await abandoned
    expect(firstEvents.failed).not.toHaveBeenCalled()
    expect(firstHost.childElementCount).toBe(0)
    secondConfig.resolve(new Response(JSON.stringify(configuration)))
    await api.install()
    await opening
    expect(api.create).toHaveBeenCalledOnce()
    const editorEvents = api.create.mock.calls[0]![1].events as { onDocumentReady: () => void }
    editorEvents.onDocumentReady()
    expect(secondEvents.ready).toHaveBeenCalledOnce()
    first.abort()
    expect(api.destroy).not.toHaveBeenCalled()
    second.abort()
  },
)

it('ignores old editor events and save results after a chat switch while a second copy mounts', async () => {
  const oldStatus = Promise.withResolvers<Response>()
  const fetch = vi.fn().mockImplementation((url: URL) => url.pathname.includes('/office/status/')
    ? oldStatus.promise : Promise.resolve(new Response(JSON.stringify(configuration))))
  vi.stubGlobal('fetch', fetch)
  const api = await apiFixture()
  const mount = onlyOfficeEditor(t).mountOfficeEditor!
  const first = new AbortController(), second = new AbortController()
  const host = document.createElement('div')
  const oldEvents = { ...callbacks(), modified: vi.fn(), saved: vi.fn(), notice: vi.fn() }
  const opening = mount(host, file, first.signal, oldEvents)
  await api.install()
  await opening
  const events = api.create.mock.calls[0]![1].events as {
    onDocumentReady: () => void; onError: () => void; onDocumentStateChange: (event: { data: boolean }) => void
  }
  events.onDocumentReady()
  expect(oldEvents.ready).toHaveBeenCalledOnce()
  document.querySelector('base')!.href = 'http://localhost:3000/api/v1/wanglab/dsh/chats/new-chat/'
  vi.stubGlobal('__DSH_STORAGE_NAMESPACE__', 'new-chat')
  const newEvents = callbacks()
  await mount(host, file, second.signal, newEvents)
  const nextContainer = host.firstElementChild
  events.onDocumentReady()
  events.onError()
  events.onDocumentStateChange({ data: true })
  oldStatus.resolve(new Response(JSON.stringify({ status: 'saved', version: 'old-late-version' })))
  await Promise.resolve()
  await Promise.resolve()
  expect(oldEvents.ready).toHaveBeenCalledOnce()
  expect(oldEvents.failed).not.toHaveBeenCalled()
  expect(oldEvents.modified).not.toHaveBeenCalled()
  expect(oldEvents.saved).not.toHaveBeenCalled()
  expect(oldEvents.notice).not.toHaveBeenCalled()
  first.abort()
  expect(host.firstElementChild).toBe(nextContainer)
  expect(api.destroy).toHaveBeenCalledOnce()
  second.abort()
  expect(host.childElementCount).toBe(0)
  expect(api.destroy).toHaveBeenCalledTimes(2)
})

it.each([[503, 'editorUnavailable'], [403, 'editorDenied'], [409, 'changed'], [500, 'editorFailed']] as const)(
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
  const editorEvents = api.create.mock.calls[0]![1].events as { onDocumentReady: () => void; onDocumentStateChange: (event: { data: boolean }) => void }
  editorEvents.onDocumentReady()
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

it.each([false, true])('reloads an external edit only when the current document has no draft (dirty=%s)', async dirty => {
  const fetch = vi.fn().mockImplementation((url: URL) => Promise.resolve(new Response(JSON.stringify(
    url.pathname.includes('/office/status/') ? { status: 'conflict', version: configuration.version } : configuration,
  ))))
  vi.stubGlobal('fetch', fetch)
  const api = await apiFixture()
  const controller = new AbortController()
  const events = { ...callbacks(), reload: vi.fn(), notice: vi.fn() }
  const loading = onlyOfficeEditor(t).mountOfficeEditor!(document.createElement('div'), file, controller.signal, events)
  await api.install()
  await loading
  const editor = api.create.mock.calls[0]![1].events as { onDocumentReady(): void; onDocumentStateChange(event: { data: boolean }): void }
  editor.onDocumentReady()
  if (dirty) editor.onDocumentStateChange({ data: true })
  await vi.waitFor(() => {
    if (dirty) expect(events.notice).toHaveBeenCalledWith(en.editorConflict)
    else expect(events.reload).toHaveBeenCalledOnce()
  })
  expect(events.reload).toHaveBeenCalledTimes(dirty ? 0 : 1)
  controller.abort()
})

it('requires a fresh choice if another workspace write overtakes the selected draft', async () => {
  let currentVersion = 'workspace-v2'
  const writes: string[] = []
  vi.stubGlobal('fetch', vi.fn(async (url: URL | string, init?: RequestInit) => {
    const path = new URL(url).pathname
    if (path.endsWith('/config')) return Response.json(configuration)
    if (path.includes('/office/status/')) return Response.json({ status: 'conflict', version: configuration.version, currentVersion })
    if (path.endsWith('/export.docx')) return new Response('draft')
    if (!path.endsWith('/upload')) throw new Error(path)
    const version = new Headers(init?.headers).get('If-Match')!
    writes.push(version)
    return new Response(null, { status: currentVersion === version ? 200 : 412 })
  }))
  const api = await apiFixture()
  const controller = new AbortController()
  const callbacksForFile = { ...callbacks(), conflict: vi.fn(), reload: vi.fn() }
  try {
    const loading = onlyOfficeEditor(t).mountOfficeEditor!(document.createElement('div'), file, controller.signal, callbacksForFile)
    await api.install()
    await loading
    const editor = api.create.mock.calls[0]![1].events as {
      onDocumentReady(): void; onDocumentStateChange(event: { data: boolean }): void
      onDownloadAs(event: { data: { url: string; fileType: string } }): Promise<void>
    }
    editor.onDocumentReady()
    editor.onDocumentStateChange({ data: true })
    await vi.waitFor(() => expect(callbacksForFile.conflict).toHaveBeenCalledOnce())
    callbacksForFile.conflict.mock.calls[0]![0]()
    expect(api.downloadAs).toHaveBeenCalledWith('docx')
    currentVersion = 'workspace-v3'
    const event = { data: { url: 'http://localhost:3000/onlyoffice/cache/files/export.docx', fileType: 'docx' } }
    await editor.onDownloadAs(event)
    await vi.waitFor(() => expect(callbacksForFile.conflict).toHaveBeenCalledTimes(2))
    expect(writes).toEqual(['workspace-v2'])
    expect(callbacksForFile.reload).not.toHaveBeenCalled()
    callbacksForFile.conflict.mock.calls[1]![0]()
    await editor.onDownloadAs(event)
    expect(writes).toEqual(['workspace-v2', 'workspace-v3'])
    expect(callbacksForFile.reload).toHaveBeenCalledOnce()
  } finally { controller.abort() }
})

it('keeps the native draft after a failed status read and closes on a confirmed retry', async () => {
  let saved = false
  let online = true
  vi.stubGlobal('fetch', vi.fn(async (url: URL) => {
    if (!url.pathname.includes('/office/status/')) return new Response(JSON.stringify(configuration))
    if (!online) return new Response(null, { status: 503 })
    return new Response(JSON.stringify({ status: saved ? 'saved' : 'editing', version: saved ? 'v2' : configuration.version }))
  }))
  const api = await apiFixture()
  const controller = new AbortController()
  const host = document.body.appendChild(document.createElement('div'))
  const events = { ...callbacks(), beforeClose: vi.fn(), saving: vi.fn(), notice: vi.fn() }
  try {
    const loading = onlyOfficeEditor(t).mountOfficeEditor!(host, file, controller.signal, events)
    await api.install()
    await loading
    const frame = host.firstElementChild!.appendChild(document.createElement('iframe'))
    const sdk = { isDocumentModified: () => !saved, asc_Save: vi.fn() }
    Object.assign(frame.contentWindow!, { Asc: { editor: sdk } })
    const editor = api.create.mock.calls[0]![1].events as { onDocumentReady(): void }
    vi.useFakeTimers()
    editor.onDocumentReady()
    await vi.advanceTimersByTimeAsync(0)
    const close = events.beforeClose.mock.calls[0]![0]
    const refresh = events.beforeClose.mock.calls[0]![1]
    const confirm = vi.spyOn(window, 'confirm').mockReturnValue(false)
    expect(refresh()).toBe(false)
    expect(confirm).toHaveBeenCalledWith(en.refreshUnsavedConfirm)
    confirm.mockRestore()
    online = false
    expect(await close()).toBe(false)
    expect(events.notice).toHaveBeenCalledWith(en.editorSaveFailed)
    online = true
    const pending = close()
    expect(close()).toBe(false)
    await vi.advanceTimersByTimeAsync(0)
    saved = true
    await vi.advanceTimersByTimeAsync(2000)
    expect(await pending).toBe(true)
    expect(sdk.asc_Save).toHaveBeenCalledTimes(2)
    expect(events.saving.mock.calls).toEqual([[true], [false], [true], [false]])
  } finally {
    controller.abort()
    host.remove()
  }
})

it('starts the configured same-origin API beside config only when an Office document opens', async () => {
  vi.stubGlobal('__DSH_ONLYOFFICE_PUBLIC_URL__', '/docs-custom')
  const deferred = Promise.withResolvers<Response>()
  const fetch = vi.fn().mockReturnValue(deferred.promise)
  vi.stubGlobal('fetch', fetch)
  const mount = onlyOfficeEditor(t).mountOfficeEditor!
  expect(fetch).not.toHaveBeenCalled()
  expect(document.querySelector('script[data-onlyoffice-api]')).toBeNull()
  const controller = new AbortController()
  const loading = mount(document.createElement('div'), file, controller.signal, callbacks())
  const script = document.querySelector<HTMLScriptElement>('script[data-onlyoffice-api]')!
  expect(script.src).toBe('http://localhost:3000/docs-custom/web-apps/apps/api/documents/api.js')
  expect(fetch).toHaveBeenCalledOnce()
  const create = vi.fn(function () { return { destroyEditor: vi.fn() } })
  vi.stubGlobal('DocsAPI', { DocEditor: create })
  script.dispatchEvent(new Event('load'))
  expect(create).not.toHaveBeenCalled()
  deferred.resolve(new Response(JSON.stringify({ ...configuration, documentServerUrl: '/docs-custom' })))
  await loading
  expect(create).toHaveBeenCalledOnce()
  controller.abort()
})

it('shares only pending same-document config and keeps another reader alive after one tab closes', async () => {
  const deferred = Promise.withResolvers<Response>()
  const fetch = vi.fn().mockReturnValueOnce(deferred.promise)
    .mockImplementation(() => Promise.resolve(new Response(JSON.stringify(configuration))))
  vi.stubGlobal('fetch', fetch)
  const api = await apiFixture()
  const mount = onlyOfficeEditor(t).mountOfficeEditor!
  const first = new AbortController(), second = new AbortController(), third = new AbortController()
  const abandoned = mount(document.createElement('div'), file, first.signal, callbacks())
  const rejection = expect(abandoned).rejects.toThrow()
  const opening = mount(document.createElement('div'), file, second.signal, callbacks())
  first.abort()
  expect(fetch.mock.calls[0]![1].signal.aborted).toBe(false)
  deferred.resolve(new Response(JSON.stringify(configuration)))
  await api.install()
  await Promise.all([rejection, opening])
  expect(fetch).toHaveBeenCalledOnce()
  expect(api.create).toHaveBeenCalledOnce()
  second.abort()
  await mount(document.createElement('div'), file, third.signal, callbacks())
  expect(fetch).toHaveBeenCalledTimes(2)
  third.abort()
})

it.each(['editor', 'unavailable', 'invalid', 'error', 'closed'] as const)('does not poll while loading or after the editor or status becomes %s', async failure => {
  const fetch = vi.fn().mockImplementation((url: URL) => Promise.resolve(
    url.pathname.includes('/office/status/')
      ? new Response(JSON.stringify({ status: failure === 'editor' ? 'editing' : failure, version: configuration.version }), { status: failure === 'unavailable' ? 404 : 200 })
      : new Response(JSON.stringify(configuration)),
  ))
  vi.stubGlobal('fetch', fetch)
  const api = await apiFixture()
  const controller = new AbortController()
  const events = { ...callbacks(), notice: vi.fn() }
  const loading = onlyOfficeEditor(t).mountOfficeEditor!(document.createElement('div'), file, controller.signal, events)
  await api.install()
  await loading
  vi.useFakeTimers()
  await vi.advanceTimersByTimeAsync(10_000)
  expect(fetch).toHaveBeenCalledOnce()
  const editorEvents = api.create.mock.calls[0]![1].events as {
    onDocumentReady: () => void; onError: () => void; onDocumentStateChange: (event: { data: boolean }) => void
  }
  editorEvents.onDocumentReady()
  await vi.advanceTimersByTimeAsync(0)
  expect(fetch).toHaveBeenCalledTimes(2)
  if (failure === 'editor') editorEvents.onError()
  else if (failure === 'closed') expect(events.notice).not.toHaveBeenCalled()
  else expect(events.notice).toHaveBeenLastCalledWith(en.editorSaveFailed)
  editorEvents.onDocumentStateChange({ data: false })
  await vi.advanceTimersByTimeAsync(10_000)
  expect(fetch).toHaveBeenCalledTimes(2)
  expect(api.destroy).not.toHaveBeenCalled()
  controller.abort()
})

it('observes an original-file save after network and service failures without reopening the editor', async () => {
  const readStatus = vi.fn()
    .mockRejectedValueOnce(new TypeError('Failed to fetch'))
    .mockResolvedValueOnce(new Response(null, { status: 503 }))
    .mockResolvedValueOnce(new Response(JSON.stringify({ status: 'saved', version: 'native-file-v2' })))
  vi.stubGlobal('fetch', vi.fn(async (url: URL) => (
    url.pathname.includes('/office/status/') ? readStatus() : new Response(JSON.stringify(configuration))
  )))
  const api = await apiFixture()
  const controller = new AbortController()
  const events = { ...callbacks(), saved: vi.fn(), notice: vi.fn() }
  try {
    const loading = onlyOfficeEditor(t).mountOfficeEditor!(document.createElement('div'), file, controller.signal, events)
    await api.install()
    await loading
    vi.useFakeTimers()
    const editor = api.create.mock.calls[0]![1].events as { onDocumentReady(): void }
    editor.onDocumentReady()
    await vi.advanceTimersByTimeAsync(2000)
    expect(readStatus).toHaveBeenCalledTimes(2)
    expect(events.notice).not.toHaveBeenCalled()
    expect(events.saved).not.toHaveBeenCalled()
    await vi.advanceTimersByTimeAsync(2000)
    expect(events.saved).toHaveBeenCalledExactlyOnceWith('native-file-v2')
    expect(api.destroy).not.toHaveBeenCalled()
    controller.abort()
    await vi.advanceTimersByTimeAsync(10_000)
    expect(readStatus).toHaveBeenCalledTimes(3)
  } finally { controller.abort() }
})

it('acknowledges modified state only after both Docs and a new original-file version are saved', async () => {
  let status = { status: 'saved', version: configuration.version }
  const fetch = vi.fn().mockImplementation((url: URL) => Promise.resolve(new Response(JSON.stringify(
    url.pathname.includes('/office/status/') ? status : configuration,
  ))))
  vi.stubGlobal('fetch', fetch)
  const api = await apiFixture()
  const controller = new AbortController()
  const events = { ...callbacks(), modified: vi.fn() }
  const loading = onlyOfficeEditor(t).mountOfficeEditor!(document.createElement('div'), file, controller.signal, events)
  await api.install()
  await loading
  vi.useFakeTimers()
  const editorEvents = api.create.mock.calls[0]![1].events as {
    onDocumentReady: () => void; onDocumentStateChange: (event: { data: boolean }) => void
  }
  editorEvents.onDocumentReady()
  await vi.advanceTimersByTimeAsync(0)
  editorEvents.onDocumentStateChange({ data: true })
  editorEvents.onDocumentStateChange({ data: false })
  await vi.advanceTimersByTimeAsync(0)
  expect(events.modified.mock.calls).toEqual([[true]])
  editorEvents.onDocumentStateChange({ data: true })
  status = { status: 'saved', version: 'native-file-v2' }
  await vi.advanceTimersByTimeAsync(2000)
  expect(events.modified.mock.calls).toEqual([[true], [true]])
  editorEvents.onDocumentStateChange({ data: false })
  await vi.advanceTimersByTimeAsync(0)
  expect(events.modified).toHaveBeenLastCalledWith(false)
  controller.abort()
})

function bodyProps(mount: OnlyOfficeBodyProps['mountOfficeEditor'], tabSignal: AbortSignal): OnlyOfficeBodyProps {
  return {
    resourceAddress: 'dsh-resource://file/session/session-a/%2Fworkspace%2Fnotes.docx',
    content: { kind: 'renderer', revision: 1, loaded: vi.fn(), failed: vi.fn(), reload: vi.fn() },
    wrap: false, addResource: vi.fn(), setResources: vi.fn(), scrollportRef: vi.fn(), t,
    useTabInfo: () => ({ tab: { signal: tabSignal } }), mountOfficeEditor: mount, onPdfPreview: vi.fn(),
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
  expect(screen.queryByRole('button', { name: en.openPdfPreview })).toBeNull()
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

it('reopens a clean Word or PowerPoint editor with the current host language', async () => {
  const mount = vi.fn<OnlyOfficeBodyProps['mountOfficeEditor']>(async () => {})
  const props = bodyProps(mount, new AbortController().signal)
  const view = render(<OnlyOfficeBody {...props} />)
  expect(mount.mock.calls[0]![4]).toBe('en')
  const originalSignal = mount.mock.calls[0]![2]
  view.rerender(<OnlyOfficeBody {...props} t={makeTranslate(zh)} />)
  expect(originalSignal.aborted).toBe(true)
  expect(mount.mock.calls[1]![4]).toBe('zh')
  view.rerender(<OnlyOfficeBody {...props} />)
  expect(mount.mock.calls[1]![2].aborted).toBe(true)
  expect(mount.mock.calls[2]![4]).toBe('en')
})

it('retains a modified editor during a language switch until its original file is saved', async () => {
  const mount = vi.fn<OnlyOfficeBodyProps['mountOfficeEditor']>(async () => {})
  const props = bodyProps(mount, new AbortController().signal)
  const view = render(<OnlyOfficeBody {...props} />)
  const originalEvents = mount.mock.calls[0]![3]
  const originalSignal = mount.mock.calls[0]![2]
  await act(async () => { originalEvents.ready('v1'); originalEvents.modified!(true) })
  view.rerender(<OnlyOfficeBody {...props} t={makeTranslate(zh)} />)
  expect(mount).toHaveBeenCalledOnce()
  expect(originalSignal.aborted).toBe(false)
  expect(screen.getByRole('status').textContent).toBe(zh.editorLanguagePending)
  await act(async () => { originalEvents.notice!(zh.editorSaveFailed) })
  expect(mount).toHaveBeenCalledOnce()
  expect(originalSignal.aborted).toBe(false)
  await act(async () => { originalEvents.saved!('v2'); originalEvents.modified!(false) })
  expect(originalSignal.aborted).toBe(true)
  expect(mount).toHaveBeenCalledTimes(2)
  expect(mount.mock.calls[1]![4]).toBe('zh')
  expect(screen.queryByText(zh.editorLanguagePending)).toBeNull()
})

function idleQueue() {
  const queued: (() => void)[] = []
  const cancel = vi.fn()
  vi.stubGlobal('requestIdleCallback', vi.fn((work: () => void) => queued.push(work)))
  vi.stubGlobal('cancelIdleCallback', cancel)
  return { queued, cancel }
}

it.each(['docx', 'pptx', undefined] as const)('preloads only listed %s assets without running a hidden editor', async format => {
  vi.stubGlobal('__DSH_ONLYOFFICE_PUBLIC_URL__', '/onlyoffice')
  const idle = idleQueue()
  const page = 'http://localhost:3000/onlyoffice/9.2.1-test/web-apps/apps/api/documents/preload.html'
  vi.stubGlobal('fetch', vi.fn().mockResolvedValue({ ok: true, url: page }))
  const warm = onlyOfficeWarmUp()
  warm.schedule(format)
  warm.schedule(format)
  expect(idle.queued).toHaveLength(1)
  expect(document.querySelector('script[data-onlyoffice-api]')).toBeNull()
  idle.queued[0]!()
  const script = document.querySelector<HTMLScriptElement>('script[data-onlyoffice-api]')!
  vi.stubGlobal('DocsAPI', { DocEditor: vi.fn() })
  script.dispatchEvent(new Event('load'))
  await vi.waitFor(() => { expect(document.querySelector('link[href$="fonts.wasm"]')).not.toBeNull() })
  const paths = Array.from(document.querySelectorAll<HTMLLinkElement>('link[rel="preload"]'), link => link.href)
  expect(paths.every(path => path.startsWith('http://localhost:3000/onlyoffice/9.2.1-test/'))).toBe(true)
  expect(paths.some(path => path.endsWith('/sdkjs/slide/sdk-all.js'))).toBe(format === 'pptx')
  expect(paths.some(path => path.endsWith('/web-apps/apps/presentationeditor/main/app.js'))).toBe(format === 'pptx')
  expect(paths.some(path => path.endsWith('/sdkjs/word/sdk-all.js'))).toBe(format === 'docx')
  expect(paths.some(path => path.endsWith('/web-apps/apps/documenteditor/main/app.js'))).toBe(format === 'docx')
  expect(document.querySelector('iframe')).toBeNull()
  warm.dispose()
  expect(document.querySelector('link[rel="preload"]')).toBeNull()
})

it('keeps a failed warm-up silent and cancels a pending one on disposal', async () => {
  vi.stubGlobal('__DSH_ONLYOFFICE_PUBLIC_URL__', '/onlyoffice')
  const idle = idleQueue()
  vi.stubGlobal('fetch', vi.fn().mockRejectedValue(new Error('offline')))
  const failed = onlyOfficeWarmUp()
  failed.schedule()
  idle.queued[0]!()
  const script = await vi.waitFor(() => document.querySelector<HTMLScriptElement>('script[data-onlyoffice-api]')!)
  script.dispatchEvent(new Event('error'))
  await vi.waitFor(() => { expect(document.querySelector('script[data-onlyoffice-api]')).toBeNull() })
  expect(document.querySelector('[data-onlyoffice-warmup]')).toBeNull()
  const pending = onlyOfficeWarmUp()
  pending.schedule()
  pending.dispose()
  expect(idle.cancel).toHaveBeenCalledOnce()
  pending.schedule()
  expect(idle.queued).toHaveLength(2)
})

it('does not warm up outside the embedded workspace or without an Office public URL', () => {
  const idle = idleQueue()
  onlyOfficeWarmUp().schedule()
  vi.stubGlobal('__DSH_EMBEDDED__', false)
  vi.stubGlobal('__DSH_ONLYOFFICE_PUBLIC_URL__', '/onlyoffice')
  onlyOfficeWarmUp().schedule()
  expect(idle.queued).toHaveLength(0)
})
