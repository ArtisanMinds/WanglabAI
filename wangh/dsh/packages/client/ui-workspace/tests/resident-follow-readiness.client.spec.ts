// @vitest-environment jsdom
/** Native readiness through the real Controller, Gateway, Connection and Workspace navigation. */
import { afterEach, expect, vi } from 'vitest'
import { createSnapshotStore } from '@deepseek-ai/dsh-client-store'
import { createClientTest, webApp, type TestClient } from '@deepseek-ai/dsh-client-test-runtime/src/assembly/index.ts'
import { ok, type RemoteMock } from '@deepseek-ai/dsh-remote-mock'
import { RemoteStreamCarrierError } from '@deepseek-ai/dsh-api-gateway/client'
import { RemoteError } from '@deepseek-ai/dsh-typert-protocol'
import { SESSION_FORMAT_VERSION, SessionId } from '@deepseek-ai/dsh-session/types'
import type { IWorkspaces } from '@deepseek-ai/dsh-api-workspace-controller/client'
import type { ClientRemote } from '@deepseek-ai/dsh-api-remotes/client'
import type { SessionFollowFrame } from '@deepseek-ai/dsh-api-session-controller/types'
import { UiWorkspaceService } from '../src/client/navigation.ts'

const it = createClientTest({ roster: webApp.closure(['@deepseek-ai/dsh-api-session-controller']) })
const ID = SessionId('held-history')
afterEach(() => { vi.unstubAllGlobals(); vi.restoreAllMocks() })

function embeddedHistory(mock: RemoteMock) {
  vi.stubGlobal('__DSH_EMBEDDED__', true)
  vi.stubGlobal('__DSH_BASE_PATH__', '/same-chat')
  vi.stubGlobal('__DSH_SESSION_ID__', ID)
  vi.stubGlobal('__DSH_WORKSPACE_ROOT__', '/workspace/chat')
  vi.stubGlobal('__WANGH_WORKSPACE__', { chatId: 'same-chat', chatPath: '/c/same-chat' })
  mock.remote.session.list.mockResolvedValue(ok({ items: [{
    sessionId: ID, updatedAt: 1, running: true, blank: false, agentAvailable: true,
  }] }))
  return vi.spyOn(window.parent, 'postMessage').mockImplementation(() => {})
}

function snapshot(): SessionFollowFrame {
  return { type: 'snapshot', header: { version: SESSION_FORMAT_VERSION, id: ID, createdAt: 0, isSeeded: false },
    cursor: -1, records: [], hasMore: false, projections: { asOfSeq: -1, values: {} },
    assistantStream: { revision: 0 } }
}

function navigate(client: TestClient): void {
  client.ctx.provide('layout', { selectPanel: vi.fn() } as never)
  const workspaces = { list: createSnapshotStore({ items: [], archivedSessionIds: [], pinnedSessionIds: [],
    phase: 'ready', state: 'idle', error: null }) } as unknown as IWorkspaces
  new UiWorkspaceService(client.ctx, {} as ClientRemote['directoryPicker'], workspaces, client.ctx.sessions,
    { pinSessionOrder: vi.fn() }, vi.fn())
}

function metadata(requestId: string, root = '/workspace/chat'): void {
  window.dispatchEvent(new MessageEvent('message', { source: window.parent, origin: window.location.origin,
    data: { type: 'wangh:dsh:chat-rebind', requestId, basePath: '/same-chat', sessionId: ID,
      workspaceRoot: root, modelId: 'same-model', workspace: { chatId: 'same-chat', sessionId: ID, chatPath: '/c/same-chat', root } } }))
}

it('awaits the existing resident follow replacement before reference readiness and reconnect ACK', async ({ mock, start }) => {
  const postMessage = embeddedHistory(mock)
  let openings = 0
  let publishReplacement: (() => void) | undefined
  mock.stream('session/follow', (_args, stream) => {
    openings++
    if (openings === 1) stream.push(snapshot())
    else publishReplacement = () => { stream.push(snapshot()) }
  })
  const client = await start()
  navigate(client)
  await vi.waitFor(() => { expect(postMessage).toHaveBeenCalledWith({ type: 'wangh:dsh:ready', sessionId: ID,
    workspaceRoot: '/workspace/chat' }, window.location.origin) })
  const binding = client.ctx.sessions.binding(ID)!
  const initialRevision = binding.eventSource.getSnapshot().revision
  postMessage.mockClear()
  client.connection.reconnect()
  // $events and follow have separate carriers; both are lost in this case.
  mock.streams.fail('session/follow', new RemoteStreamCarrierError('native follow generation lost'))
  await vi.waitFor(() => {
    expect(client.connection.generation.getSnapshot()?.id).toBe(2)
    expect(openings).toBe(2)
  })
  using acquisition = client.ctx.sessions.retain(ID, { source: 'workspaceOperation' })
  let settled = false
  void acquisition.ready.then(() => { settled = true })
  await client.flush()
  expect(binding.session.getSnapshot().openState).toBe('loading')
  expect(binding.eventSource.getSnapshot().revision).toBe(initialRevision)
  expect(settled).toBe(false)
  expect(openings).toBe(2)
  expect(postMessage).not.toHaveBeenCalled()
  publishReplacement?.()
  await acquisition.ready
  await vi.waitFor(() => { expect(postMessage).toHaveBeenCalledWith({ type: 'wangh:dsh:ready', sessionId: ID,
    workspaceRoot: '/workspace/chat' }, window.location.origin) })
  expect(acquisition.binding).toBe(binding)
  expect(binding.eventSource.getSnapshot().revision).toBeGreaterThan(initialRevision)
  expect(binding.session.getSnapshot().openState).toBe('open')
  expect(openings).toBe(2)
}, 60_000)

it('keeps a healthy follow ready across events-only recovery and ACKs same-generation folder metadata immediately', async ({ mock, start }) => {
  const postMessage = embeddedHistory(mock)
  mock.stream('session/follow', (_args, stream) => { stream.push(snapshot()) })
  const client = await start()
  navigate(client)
  await vi.waitFor(() => { expect(postMessage).toHaveBeenCalled() })
  const binding = client.ctx.sessions.binding(ID)
  postMessage.mockClear()
  client.connection.reconnect()
  await vi.waitFor(() => {
    expect(client.connection.generation.getSnapshot()?.id).toBe(2)
    expect(postMessage).toHaveBeenCalledWith({ type: 'wangh:dsh:ready', sessionId: ID,
      workspaceRoot: '/workspace/chat' }, window.location.origin)
  })
  expect(client.ctx.sessions.binding(ID)).toBe(binding)
  expect(mock.log.streams('session/follow')).toHaveLength(1)
  postMessage.mockClear()
  metadata('folder-metadata', '/workspace/folder')
  expect(postMessage).toHaveBeenLastCalledWith({ type: 'wangh:dsh:chat-rebound', requestId: 'folder-metadata',
    sessionId: ID, workspaceRoot: '/workspace/folder' }, window.location.origin)
  expect(mock.log.streams('session/follow')).toHaveLength(1)
  expect(mock.remote.session.create).not.toHaveBeenCalled()
})

it('settles a failed replacement as native error and allows the existing target to recover', async ({ mock, start }) => {
  const postMessage = embeddedHistory(mock)
  let openings = 0
  let rejectReplacement: (() => void) | undefined
  mock.stream('session/follow', (_args, stream) => {
    openings++
    if (openings === 2) rejectReplacement = () => {
      stream.fail(new RemoteError('session/not-found', 'replacement unavailable', { sessionId: ID }))
    }
    else stream.push(snapshot())
  })
  const client = await start()
  navigate(client)
  await vi.waitFor(() => { expect(postMessage).toHaveBeenCalled() })
  const binding = client.ctx.sessions.binding(ID)!
  postMessage.mockClear()
  client.connection.reconnect()
  mock.streams.fail('session/follow', new RemoteStreamCarrierError('native follow generation lost'))
  await vi.waitFor(() => { expect(openings).toBe(2) })
  using acquisition = client.ctx.sessions.retain(ID, { source: 'workspaceOperation' })
  await client.flush()
  expect(postMessage).not.toHaveBeenCalled()
  rejectReplacement?.()
  await expect(acquisition.ready).resolves.toBe(binding)
  await vi.waitFor(() => { expect(postMessage).toHaveBeenCalledWith({ type: 'wangh:dsh:runtime-state',
    sessionId: ID, ready: false, error: 'session/not-found: replacement unavailable' }, window.location.origin) })
  expect(binding.session.getSnapshot().openState).toBe('error')
  metadata('retry-existing-history')
  await vi.waitFor(() => { expect(postMessage).toHaveBeenLastCalledWith({ type: 'wangh:dsh:chat-rebound',
    requestId: 'retry-existing-history', sessionId: ID, workspaceRoot: '/workspace/chat' }, window.location.origin) })
  expect(binding.session.getSnapshot().openState).toBe('open')
  expect(openings).toBe(3)
  expect(mock.remote.session.create).not.toHaveBeenCalled()
})
