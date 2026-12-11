// @vitest-environment jsdom
/** Native readiness through the real Controller, Gateway, Connection and Workspace navigation. */
import { afterEach, expect, vi } from 'vitest'
import { createSnapshotStore } from '@deepseek-ai/dsh-client-store'
import { createClientTest, webApp, type TestClient } from '@deepseek-ai/dsh-client-test-runtime/src/assembly/index.ts'
import { ok, type RemoteMock } from '@deepseek-ai/dsh-remote-mock'
import { RemoteStreamCarrierError } from '@deepseek-ai/dsh-api-gateway/client'
import { RemoteError, type RemoteResult } from '@deepseek-ai/dsh-typert-protocol'
import { SESSION_FORMAT_VERSION, SessionId } from '@deepseek-ai/dsh-session/types'
import type { IWorkspaces } from '@deepseek-ai/dsh-api-workspace-controller/client'
import type { ClientRemote } from '@deepseek-ai/dsh-api-remotes/client'
import type { SessionFollowFrame, SessionFollowRequest, SessionListValue } from '@deepseek-ai/dsh-api-session-controller/types'
import { UiWorkspaceService } from '../src/client/navigation.ts'
import { provideSessionStatus } from './session-status.client.ts'

const it = createClientTest({ roster: webApp.closure(['@deepseek-ai/dsh-api-session-controller']) })
const ID = SessionId('held-history')
afterEach(() => { vi.unstubAllGlobals(); vi.restoreAllMocks() })

function embeddedHistory(mock: RemoteMock, agentPreset?: string,
  imageGeneration?: { resolution: '1K' | '2K' | '4K'; aspectRatio: string }) {
  vi.stubGlobal('__DSH_EMBEDDED__', true)
  vi.stubGlobal('__DSH_BASE_PATH__', '/same-chat')
  vi.stubGlobal('__DSH_SESSION_ID__', ID)
  vi.stubGlobal('__DSH_WORKSPACE_ROOT__', '/workspace/chat')
  vi.stubGlobal('__WANGH_WORKSPACE__', { chatId: 'same-chat', chatPath: '/c/same-chat' })
  mock.remote.session.list.mockResolvedValue(ok({ items: [{
    sessionId: ID, updatedAt: 1, running: true, blank: false, agentAvailable: true,
    ...(agentPreset === undefined && imageGeneration === undefined ? {} : {
      projections: { kind: 'sequenced' as const, asOfSeq: -1, values: {
        ...(agentPreset === undefined ? {} : { agentPreset }),
        ...(imageGeneration === undefined ? {} : { modelSelection: {
          lastUsed: null, next: { provider: 'wangh', model: 'same-model', imageGeneration },
        } }),
      } },
    }),
  }] }))
  const postMessage = vi.fn<(message: { recoverable?: boolean }, origin?: string | WindowPostMessageOptions) => void>()
  vi.spyOn(window.parent, 'postMessage').mockImplementation(postMessage)
  return postMessage
}

function snapshot(): Extract<SessionFollowFrame, { type: 'snapshot' }> {
  return { type: 'snapshot', header: { version: SESSION_FORMAT_VERSION, id: ID, createdAt: 0, isSeeded: false },
    cursor: -1, records: [], hasMore: false, projections: { asOfSeq: -1, values: {} },
    assistantStream: { revision: 0 } }
}

function embeddedDraft(mock: RemoteMock) {
  const postMessage = embeddedHistory(mock)
  vi.stubGlobal('__WANGH_WORKSPACE__', { chatId: 'same-chat', chatPath: '/' })
  mock.remote.session.list.mockResolvedValue(ok({ items: [{
    sessionId: ID, updatedAt: 1, running: false, blank: true, agentAvailable: true,
  }] }))
  return postMessage
}

function draftSnapshot(): Extract<SessionFollowFrame, { type: 'snapshot' }> {
  return { ...snapshot(), projections: { asOfSeq: -1, values: {
    modelSelection: { lastUsed: null, next: { provider: 'wangh', model: 'same-model' } },
  } } }
}

function navigate(client: TestClient): UiWorkspaceService {
  client.ctx.provide('layout', { selectPanel: vi.fn() } as never)
  provideSessionStatus(client.ctx)
  const workspaces = { list: createSnapshotStore({ items: [], archivedSessionIds: [], pinnedSessionIds: [],
    phase: 'ready', state: 'idle', error: null }) } as unknown as IWorkspaces
  return new UiWorkspaceService(client.ctx, {} as ClientRemote['directoryPicker'], workspaces, client.ctx.sessions,
    { pinSessionOrder: vi.fn(), placeForkOrder: vi.fn() }, vi.fn(), createSnapshotStore<number | undefined>(10))
}

async function commitMain(client: TestClient, navigation: UiWorkspaceService, id = ID): Promise<void> {
  await vi.waitFor(() => {
    expect(client.ctx.sessions.binding(id)?.session.getSnapshot().openState).toBe('open')
    expect(client.ctx.sessions.retainInfo(id).getSnapshot().retainedBy.mainView).toBeGreaterThan(0)
  })
  navigation.mainRendered(id)
}

function metadata(requestId: string, root = '/workspace/chat'): void {
  window.dispatchEvent(new MessageEvent('message', { source: window.parent, origin: window.location.origin,
    data: { type: 'wangh:dsh:chat-rebind', requestId, basePath: '/same-chat', sessionId: ID,
      workspaceRoot: root, modelId: 'same-model', workspace: { chatId: 'same-chat', sessionId: ID, chatPath: '/c/same-chat', root } } }))
}

it.for(['create', 'snapshot'] as const)('keeps a draft pending until creation and native follow succeed when %s settles last', { timeout: 60_000 }, async (last, { mock, start }) => {
  const postMessage = embeddedDraft(mock)
  const creation = Promise.withResolvers<RemoteResult<{ sessionId: SessionId }>>()
  mock.remote.session.create.mockReturnValue(creation.promise)
  let publishSnapshot: (() => void) | undefined
  mock.stream('session/follow', (_args, stream) => {
    publishSnapshot = () => { stream.push(draftSnapshot()) }
  })
  const client = await start()
  const navigation = navigate(client)
  await vi.waitFor(() => { expect(publishSnapshot).toBeDefined() })
  const binding = client.ctx.sessions.binding(ID)!
  expect(binding.session.getSnapshot().openState).toBe('loading')
  expect(binding.session.projections.faceOf('modelSelection').getSnapshot()).toBeUndefined()
  expect(client.ctx.sessions.retainInfo(ID).getSnapshot()).toMatchObject({
    referenceCount: 1, retainedBy: { workspaceOperation: 1 },
  })
  if (last === 'create') publishSnapshot?.()
  else creation.resolve(ok({ sessionId: ID }))
  await client.flush()
  expect(postMessage).not.toHaveBeenCalled()
  expect(client.ctx.sessions.retainInfo(ID).getSnapshot().retainedBy.mainView).toBeUndefined()
  if (last === 'create') creation.resolve(ok({ sessionId: ID }))
  else publishSnapshot?.()
  await commitMain(client, navigation)
  await vi.waitFor(() => { expect(postMessage).toHaveBeenCalledWith({
    type: 'wangh:dsh:ready', sessionId: ID, workspaceRoot: '/workspace/chat',
  }, window.location.origin) })
  expect(client.ctx.sessions.binding(ID)).toBe(binding)
  expect(binding.session.getSnapshot().openState).toBe('open')
  expect(binding.session.projections.faceOf('modelSelection').getSnapshot()).toEqual({
    lastUsed: null, next: { provider: 'wangh', model: 'same-model' },
  })
  expect(client.ctx.sessions.retainInfo(ID).getSnapshot()).toMatchObject({
    referenceCount: 1, retainedBy: { mainView: 1 },
  })
  expect(client.ctx.sessions.retainInfo(ID).getSnapshot().retainedBy.workspaceOperation).toBeUndefined()
  expect(mock.remote.session.create).toHaveBeenCalledOnce()
  expect(mock.log.streams('session/follow')).toHaveLength(1)
})

it('refuses draft readiness when its first native follow fails after creation', async ({ mock, start }) => {
  const postMessage = embeddedDraft(mock)
  mock.remote.session.create.mockResolvedValue(ok({ sessionId: ID }))
  let failSnapshot: (() => void) | undefined
  mock.stream('session/follow', (_args, stream) => {
    failSnapshot = () => { stream.fail(new RemoteError('session/not-found', 'draft unavailable', { sessionId: ID })) }
  })
  const client = await start()
  navigate(client)
  await vi.waitFor(() => { expect(failSnapshot).toBeDefined() })
  await client.flush()
  expect(postMessage).not.toHaveBeenCalled()
  expect(client.ctx.sessions.retainInfo(ID).getSnapshot().retainedBy.mainView).toBeUndefined()
  failSnapshot?.()
  await vi.waitFor(() => { expect(postMessage).toHaveBeenCalledExactlyOnceWith({
    type: 'wangh:dsh:runtime-state', sessionId: ID, ready: false,
    error: 'session/not-found: draft unavailable',
  }, window.location.origin) })
  expect(client.ctx.sessions.binding(ID)).toBeUndefined()
  expect(client.ctx.sessions.retainInfo(ID).getSnapshot().referenceCount).toBe(0)
}, 60_000)

it.for(['retarget', 'dispose'] as const)('releases a created draft with pending native follow on %s', { timeout: 60_000 }, async (cancellation, { mock, start }) => {
  const postMessage = embeddedDraft(mock)
  mock.remote.session.create.mockResolvedValue(ok({ sessionId: ID }))
  mock.stream('session/follow', () => {})
  const client = await start()
  const sessions = client.ctx.sessions
  const retention = sessions.retainInfo(ID)
  const navigation = navigate(client)
  await vi.waitFor(() => { expect(mock.log.streams('session/follow')).toHaveLength(1) })
  await client.flush()
  expect(postMessage).not.toHaveBeenCalled()
  expect(client.ctx.sessions.retainInfo(ID).getSnapshot()).toMatchObject({
    referenceCount: 1, retainedBy: { workspaceOperation: 1 },
  })
  if (cancellation === 'dispose') await client.ctx.fiber.dispose()
  else window.dispatchEvent(new MessageEvent('message', { source: window.parent, origin: window.location.origin,
    data: { type: 'wangh:dsh:chat-rebind', requestId: 'replace-pending-draft', basePath: '/next-chat',
      sessionId: 'next-history', workspaceRoot: '/workspace/next', modelId: 'same-model',
      workspace: { chatId: 'next-chat', sessionId: 'next-history', chatPath: '/c/next-chat', root: '/workspace/next' } } }))
  await vi.waitFor(() => { expect(retention.getSnapshot().referenceCount).toBe(0) })
  navigation.mainRendered(ID)
  await client.flush()
  expect(sessions.binding(ID)).toBeUndefined()
  expect(postMessage).not.toHaveBeenCalledWith(expect.objectContaining({ sessionId: ID }), window.location.origin)
})

it('opens the host-addressed history before any native catalog row arrives', async ({ mock, start }) => {
  const postMessage = embeddedHistory(mock)
  const discovery = Promise.withResolvers<RemoteResult<SessionListValue>>()
  mock.remote.session.list.mockReturnValue(discovery.promise)
  mock.stream('session/follow', (_args, stream) => { stream.push(snapshot()) })
  const client = await start()
  const navigation = navigate(client)
  await client.flush()
  expect(mock.remote.session.list).toHaveBeenCalledOnce()
  expect(postMessage).not.toHaveBeenCalled()
  navigation.mainRendered(SessionId('another-history'))
  await client.flush()
  expect(postMessage).not.toHaveBeenCalled()
  await commitMain(client, navigation)
  await vi.waitFor(() => { expect(postMessage).toHaveBeenCalledWith({ type: 'wangh:dsh:ready', sessionId: ID,
    workspaceRoot: '/workspace/chat' }, window.location.origin) })
  const binding = client.ctx.sessions.binding(ID)
  expect(binding?.session.getSnapshot().openState).toBe('open')
  expect(mock.remote.session.create).not.toHaveBeenCalled()
  expect(mock.log.streams('session/follow')).toHaveLength(1)
  discovery.resolve(ok({ items: [] }))
  await client.flush()
  expect(client.ctx.sessions.binding(ID)).toBe(binding)
  expect(client.ctx.sessions.list.getSnapshot().ids).not.toContain(ID)
  expect(mock.remote.session.list).toHaveBeenCalledOnce()
}, 60_000)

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
  const navigation = navigate(client)
  await commitMain(client, navigation)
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
  expect(postMessage).toHaveBeenCalledExactlyOnceWith({ type: 'wangh:dsh:runtime-state', sessionId: ID,
    ready: false, recoverable: true, error: 'connection-connecting', chatId: 'same-chat',
    workspaceRoot: '/workspace/chat' }, window.location.origin)
  publishReplacement?.()
  await acquisition.ready
  await commitMain(client, navigation)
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
  const navigation = navigate(client)
  await commitMain(client, navigation)
  await vi.waitFor(() => { expect(postMessage).toHaveBeenCalled() })
  const binding = client.ctx.sessions.binding(ID)
  postMessage.mockClear()
  client.connection.reconnect()
  await vi.waitFor(() => { expect(client.connection.generation.getSnapshot()?.id).toBe(2) })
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
  const navigation = navigate(client)
  await commitMain(client, navigation)
  await vi.waitFor(() => { expect(postMessage).toHaveBeenCalled() })
  const binding = client.ctx.sessions.binding(ID)!
  postMessage.mockClear()
  client.connection.reconnect()
  mock.streams.fail('session/follow', new RemoteStreamCarrierError('native follow generation lost'))
  await vi.waitFor(() => { expect(openings).toBe(2) })
  using acquisition = client.ctx.sessions.retain(ID, { source: 'workspaceOperation' })
  await client.flush()
  expect(postMessage).toHaveBeenCalledExactlyOnceWith({ type: 'wangh:dsh:runtime-state', sessionId: ID,
    ready: false, recoverable: true, error: 'connection-connecting', chatId: 'same-chat',
    workspaceRoot: '/workspace/chat' }, window.location.origin)
  rejectReplacement?.()
  await expect(acquisition.ready).resolves.toBe(binding)
  await vi.waitFor(() => { expect(postMessage).toHaveBeenCalledWith({ type: 'wangh:dsh:runtime-state',
    sessionId: ID, ready: false, recoverable: true, chatId: 'same-chat', workspaceRoot: '/workspace/chat',
    error: 'session/not-found: replacement unavailable' }, window.location.origin) })
  expect(binding.session.getSnapshot().openState).toBe('error')
  metadata('retry-existing-history')
  await commitMain(client, navigation)
  await vi.waitFor(() => { expect(postMessage).toHaveBeenLastCalledWith({ type: 'wangh:dsh:chat-rebound',
    requestId: 'retry-existing-history', sessionId: ID, workspaceRoot: '/workspace/chat' }, window.location.origin) })
  expect(binding.session.getSnapshot().openState).toBe('open')
  expect(openings).toBe(3)
  expect(mock.remote.session.create).not.toHaveBeenCalled()
})

it('publishes one loss notification and reconnects the same resident binding after host recovery', async ({ mock, start }) => {
  const imageGeneration = { resolution: '2K' as const, aspectRatio: '16:9' }
  const postMessage = embeddedHistory(mock, 'standard', imageGeneration)
  mock.stream('session/follow', (_args, stream) => {
    const frame = snapshot()
    stream.push({ ...frame, projections: { asOfSeq: -1, values: { agentPreset: 'standard',
      modelSelection: { lastUsed: null, next: { provider: 'wangh', model: 'same-model', imageGeneration } },
    } } })
  })
  const client = await start()
  const navigation = navigate(client)
  await commitMain(client, navigation)
  await vi.waitFor(() => { expect(postMessage).toHaveBeenCalledWith({ type: 'wangh:dsh:ready', sessionId: ID,
    workspaceRoot: '/workspace/chat' }, window.location.origin) })
  expect(postMessage.mock.calls.some(([message]) => message.recoverable === true)).toBe(false)
  const binding = client.ctx.sessions.binding(ID)
  let publishConnection: (() => void) | undefined
  mock.stream('$events', (_args, stream) => {
    publishConnection = () => { stream.push({ type: 'ready', clientId: 'restored-client', host: { home: '/home/mock' } }) }
  })
  postMessage.mockClear()
  client.connection.reconnect()
  await vi.waitFor(() => { expect(mock.log.streams('$events')).toHaveLength(2) })
  expect(client.connection.generation.getSnapshot()).toBeUndefined()
  expect(postMessage).toHaveBeenCalledExactlyOnceWith({ type: 'wangh:dsh:runtime-state', sessionId: ID,
    ready: false, recoverable: true, error: 'connection-connecting', agentPreset: 'standard', imageGeneration,
    chatId: 'same-chat', workspaceRoot: '/workspace/chat' }, window.location.origin)
  const reconnect = vi.spyOn(client.connection, 'reconnect')
  metadata('recover-resident')
  expect(reconnect).toHaveBeenCalledOnce()
  await vi.waitFor(() => { expect(mock.log.streams('$events')).toHaveLength(3) })
  expect(postMessage.mock.calls.filter(([message]) => message.recoverable === true)).toHaveLength(1)
  publishConnection?.()
  await vi.waitFor(() => { expect(client.connection.generation.getSnapshot()).toBeDefined() })
  await commitMain(client, navigation)
  await vi.waitFor(() => { expect(postMessage).toHaveBeenLastCalledWith({ type: 'wangh:dsh:chat-rebound',
    requestId: 'recover-resident', sessionId: ID, workspaceRoot: '/workspace/chat' }, window.location.origin) })
  expect(client.ctx.sessions.binding(ID)).toBe(binding)
  expect(client.ctx.sessions.list.getSnapshot().byId[ID]?.projectionValues?.agentPreset).toBe('standard')
  expect(client.ctx.sessions.list.getSnapshot().byId[ID]?.projectionValues?.modelSelection?.next?.imageGeneration)
    .toEqual(imageGeneration)
  expect(mock.log.streams('session/follow')).toHaveLength(1)
  expect(mock.remote.session.create).not.toHaveBeenCalled()
})

it('reconnects the selected subagent and only opens a new root on host retarget', async ({ mock, start }) => {
  const child = SessionId('child-history')
  const nextRoot = SessionId('next-history')
  const postMessage = embeddedHistory(mock)
  mock.remote.session.projections.mockResolvedValue(ok({ kind: 'sequenced', asOfSeq: -1, values: {} }))
  let childFollows = 0
  let publishChild: (() => void) | undefined
  mock.stream('session/follow', ([request], stream) => {
    const address = (request as SessionFollowRequest).address
    const id = address.kind === 'session' ? address.sessionId : address.childSessionId
    const baseline = snapshot()
    const publish = (): void => { stream.push({ ...baseline, header: { ...baseline.header, id } }) }
    if (id === child && ++childFollows === 2) publishChild = publish
    else publish()
  })
  const client = await start()
  const navigation = navigate(client)
  await commitMain(client, navigation)
  navigation.openSession({ parentSessionId: ID, childSessionId: child, mode: 'one-shot' })
  await commitMain(client, navigation, child)
  const childBinding = client.ctx.sessions.binding(child)
  postMessage.mockClear()
  client.connection.reconnect()
  mock.streams.fail('session/follow', new RemoteStreamCarrierError('native follow generation lost'))
  metadata('recover-child')
  await vi.waitFor(() => { expect(publishChild).toBeDefined() })
  expect(client.ctx.sessions.retainInfo(child).getSnapshot().retainedBy.mainView).toBe(1)
  expect(client.ctx.sessions.retainInfo(ID).getSnapshot().retainedBy.mainView).toBeUndefined()
  expect(postMessage).not.toHaveBeenCalledWith(expect.objectContaining({ type: 'wangh:dsh:chat-rebound' }), window.location.origin)
  publishChild?.()
  await vi.waitFor(() => { expect(postMessage).toHaveBeenLastCalledWith({ type: 'wangh:dsh:chat-rebound',
    requestId: 'recover-child', sessionId: ID, workspaceRoot: '/workspace/chat' }, window.location.origin) })
  expect(client.ctx.sessions.binding(child)).toBe(childBinding)
  const addresses = mock.log.streams('session/follow').map(({ args }) => (args[0] as SessionFollowRequest).address)
  expect(addresses).toHaveLength(4)
  expect(addresses.filter(address => address.kind === 'session' && address.sessionId === ID)).toHaveLength(2)
  expect(addresses.filter(address => address.kind === 'subagent' && address.childSessionId === child)).toHaveLength(2)
  expect(client.ctx.sessions.retainInfo(ID).getSnapshot().retainedBy.recentViews).toBe(1)

  const followsBeforeRetarget = mock.log.streams('session/follow').length
  window.dispatchEvent(new MessageEvent('message', { source: window.parent, origin: window.location.origin,
    data: { type: 'wangh:dsh:chat-rebind', requestId: 'switch-root', basePath: '/next-chat', sessionId: nextRoot,
      workspaceRoot: '/workspace/next', modelId: 'same-model',
      workspace: { chatId: 'next-chat', sessionId: nextRoot, chatPath: '/c/next-chat', root: '/workspace/next' } } }))
  await commitMain(client, navigation, nextRoot)
  await vi.waitFor(() => { expect(postMessage).toHaveBeenLastCalledWith({ type: 'wangh:dsh:chat-rebound',
    requestId: 'switch-root', sessionId: nextRoot, workspaceRoot: '/workspace/next' }, window.location.origin) })
  expect(client.ctx.sessions.retainInfo(child).getSnapshot().retainedBy.mainView).toBeUndefined()
  expect(client.ctx.sessions.retainInfo(child).getSnapshot().retainedBy.recentViews).toBeUndefined()
  expect(client.ctx.sessions.retainInfo(ID).getSnapshot().retainedBy.recentViews).toBeUndefined()
  expect(mock.log.streams('session/follow').slice(followsBeforeRetarget).map(({ args }) =>
    (args[0] as SessionFollowRequest).address)).toEqual([{ kind: 'session', sessionId: nextRoot }])
  expect(mock.remote.session.create).not.toHaveBeenCalled()
})

it('does not report a planned host retarget as a recoverable carrier failure', async ({ mock, start }) => {
  const postMessage = embeddedHistory(mock)
  mock.stream('session/follow', (_args, stream) => { stream.push(snapshot()) })
  const client = await start()
  const navigation = navigate(client)
  await commitMain(client, navigation)
  await vi.waitFor(() => { expect(postMessage).toHaveBeenCalledWith({ type: 'wangh:dsh:ready', sessionId: ID,
    workspaceRoot: '/workspace/chat' }, window.location.origin) })
  postMessage.mockClear()
  window.dispatchEvent(new MessageEvent('message', { source: window.parent, origin: window.location.origin,
    data: { type: 'wangh:dsh:chat-rebind', requestId: 'planned-navigation', basePath: '/another-chat', sessionId: ID,
      workspaceRoot: '/workspace/chat', modelId: 'same-model',
      workspace: { chatId: 'another-chat', sessionId: ID, chatPath: '/c/another-chat', root: '/workspace/chat' } } }))
  await vi.waitFor(() => { expect(client.connection.generation.getSnapshot()?.id).toBe(2) })
  await commitMain(client, navigation)
  await vi.waitFor(() => { expect(postMessage).toHaveBeenLastCalledWith({ type: 'wangh:dsh:chat-rebound',
    requestId: 'planned-navigation', sessionId: ID, workspaceRoot: '/workspace/chat' }, window.location.origin) })
  expect(postMessage.mock.calls.some(([message]) => message.recoverable === true)).toBe(false)
  expect(mock.remote.session.create).not.toHaveBeenCalled()
})

it.for(['local', 'host', 'none'] as const)('keeps the replaced history selected until an edit replacement opens (announcement: %s)', { timeout: 60_000 }, async (announcement, { mock, start }) => {
  const announced = announcement !== 'none'
  const postMessage = embeddedHistory(mock)
  const NEXT = SessionId('edited-history')
  let publishNext: (() => void) | undefined
  mock.stream('session/follow', (args, stream) => {
    if (!JSON.stringify(args[0]).includes(NEXT)) { stream.push(snapshot()); return }
    publishNext = () => { stream.push({ ...snapshot(), header: { ...snapshot().header, id: NEXT } }) }
  })
  const client = await start()
  const navigation = navigate(client)
  await commitMain(client, navigation)
  await vi.waitFor(() => { expect(postMessage).toHaveBeenCalledWith({ type: 'wangh:dsh:ready', sessionId: ID,
    workspaceRoot: '/workspace/chat' }, window.location.origin) })
  postMessage.mockClear()
  if (announcement === 'local') window.dispatchEvent(new CustomEvent('wangh:dsh:message-edit-rebind', {
    detail: { sourceSessionId: ID, sessionId: NEXT },
  }))
  window.dispatchEvent(new MessageEvent('message', { source: window.parent, origin: window.location.origin,
    data: { type: 'wangh:dsh:chat-rebind', requestId: 'edit-replacement', basePath: '/same-chat', sessionId: NEXT,
      workspaceRoot: '/workspace/chat', modelId: 'same-model',
      ...(announcement === 'host' ? { replacesSessionId: ID } : {}),
      workspace: { chatId: 'same-chat', sessionId: NEXT, chatPath: '/c/same-chat', root: '/workspace/chat' } } }))
  await vi.waitFor(() => { expect(publishNext).toBeDefined() })
  await client.flush()
  const sessions = client.ctx.sessions
  // An unannounced retarget keeps the existing behavior: select the target at once.
  expect(sessions.retainInfo(NEXT).getSnapshot().retainedBy.mainView).toBe(announced ? undefined : 1)
  expect(document.documentElement.hasAttribute('data-dsh-main-replacing')).toBe(announced)
  expect(sessions.retainInfo(ID).getSnapshot().retainedBy.mainView ?? 0).toBe(announced ? 1 : 0)
  publishNext?.()
  await commitMain(client, navigation, NEXT)
  await vi.waitFor(() => { expect(postMessage).toHaveBeenLastCalledWith({ type: 'wangh:dsh:chat-rebound',
    requestId: 'edit-replacement', sessionId: NEXT, workspaceRoot: '/workspace/chat' }, window.location.origin) })
  expect(document.documentElement.hasAttribute('data-dsh-main-replacing')).toBe(false)
  expect(sessions.retainInfo(NEXT).getSnapshot()).toMatchObject({ referenceCount: 1, retainedBy: { mainView: 1 } })
  expect(sessions.retainInfo(ID).getSnapshot().retainedBy.mainView).toBeUndefined()
})
