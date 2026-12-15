// @vitest-environment jsdom
import { afterEach, describe, expect, it, vi } from 'vitest'
import type { SessionFace } from '@deepseek-ai/dsh-api-session-controller/client'
import type { ModelSelection } from '@deepseek-ai/dsh-api-session-controller/types'
import type { ChatNode } from '../src/client/contract/chat-nodes.ts'
import { brandString } from '@deepseek-ai/dsh-brand'
import type { AttachmentIdType } from '@deepseek-ai/dsh-attachment'
import { canEditEmbeddedMessage, editEmbeddedMessage } from '../src/client/embedded-message-edit.ts'
import { takeEditLanding } from '../src/client/chat/edit-landing.ts'
afterEach(() => { vi.unstubAllGlobals(); for (const key of ['__DSH_EMBEDDED__', '__DSH_READ_ONLY__', '__DSH_BASE_PATH__', '__DSH_SESSION_ID__', '__WANGH_WORKSPACE__']) delete (window as unknown as Record<string, unknown>)[key] })
const message = { seq: 7, content: [{ type: 'image', attachment: { attachmentId: 'image-1' } }, { type: 'text', text: 'Revised' }] } as unknown as ChatNode<'user'>['data']
function setup(next?: ModelSelection, capabilities: { enabledTools?: unknown; enabledSkills?: unknown } = {}) {
 Object.assign(window, { __DSH_EMBEDDED__: true, __DSH_BASE_PATH__: '/api/v1/wanglab/dsh/chats/chat-1', __DSH_SESSION_ID__: 'session-1', __WANGH_WORKSPACE__: { chatId: 'chat-1' } })
 return { sessionId: 'session-1', projections: { faceOf: (key: string) => ({ getSnapshot: () => key === 'modelSelection' ? {
   lastUsed: { provider: 'openai', model: 'previous-model', reasoningEffort: 'low' }, next,
 } : capabilities[key as keyof typeof capabilities] }) }, readAttachment: vi.fn(async () => ({ ok: true, value: { data: new Uint8Array([1, 2, 3]), attachment: { mediaType: 'image/png', name: 'test.png' } } })) } as unknown as SessionFace
}
describe('embedded message edit route', () => {
 it('offers editing only in the writable host conversation', () => {
  const { sessionId } = setup()
  expect(canEditEmbeddedMessage(sessionId)).toBe(true)
  Object.assign(window, { __DSH_READ_ONLY__: true })
  expect(canEditEmbeddedMessage(sessionId)).toBe(false)
  Object.assign(window, { __DSH_READ_ONLY__: false, __DSH_SESSION_ID__: 'side-session' })
  expect(canEditEmbeddedMessage(sessionId)).toBe(false)
 })
 it.each([
  { provider: 'openai', model: 'previous-model', reasoningEffort: 'high' },
  { provider: 'google', model: 'current-model', reasoningEffort: 'medium' },
  { provider: 'google', model: 'current-model' },
 ])('submits the current model and effort instead of the edited turn selection: %o', async selection => {
  const session = setup(selection)
  const fetch = vi.fn<typeof globalThis.fetch>(async () => new Response(JSON.stringify({ result: { ok: true }, workspace: { chatId: 'chat-1', sessionId: 'session-2', root: '/workspace' } })))
  vi.stubGlobal('fetch', fetch)
  await editEmbeddedMessage(session, message, 'Failed')
  expect(JSON.parse(String(fetch.mock.calls[0]![1]?.body)).selection).toEqual(selection)
 })
 it('keeps durable files without reading or uploading their bytes in the browser', async () => {
  const session = setup()
  const file = { type: 'file', attachment: { attachmentId: brandString<AttachmentIdType>('sha256:' + 'a'.repeat(64)), name: 'paste.txt', bytes: 33_000 } } as const
  const revised = { ...message, content: [file, { type: 'text', text: 'Revised' } as const] }
  const fetch = vi.fn<typeof globalThis.fetch>(async () => new Response(JSON.stringify({ result: { ok: true }, workspace: { chatId: 'chat-1', sessionId: 'session-2', root: '/workspace' } })))
  vi.stubGlobal('fetch', fetch)
  await editEmbeddedMessage(session, revised, 'Failed')
  expect(session.readAttachment).not.toHaveBeenCalled()
  expect(fetch).toHaveBeenCalledTimes(1)
  expect(JSON.parse(String(fetch.mock.calls[0]![1]?.body))).toMatchObject({ content: [file, { type: 'text', text: 'Revised' }] })
 })
 it('submits current tool and skill selections with the edit, preserving explicit empty and disabled values', async () => {
  const capabilities = {
   enabledTools: { tools: ['read', 'web_search'], subagentsEnabled: false },
   enabledSkills: { skills: [] },
  }
  const session = setup(undefined, capabilities)
  const fetch = vi.fn<typeof globalThis.fetch>(async () => new Response(JSON.stringify({ result: { ok: true }, workspace: { chatId: 'chat-1', sessionId: 'session-2', root: '/workspace' } })))
  vi.stubGlobal('fetch', fetch)
  await editEmbeddedMessage(session, message, 'Failed')
  expect(JSON.parse(String(fetch.mock.calls[0]![1]?.body))).toMatchObject({
   enabledTools: capabilities.enabledTools,
   enabledSkills: capabilities.enabledSkills,
  })
 })
 it('does not submit an image edit from a stale session', async () => {
  const session = setup()
  Object.assign(window, { __DSH_SESSION_ID__: 'another', __DSH_BASE_PATH__: '/api/v1/wanglab/dsh/chats/another' })
  const fetch = vi.fn()
  vi.stubGlobal('fetch', fetch)
  await expect(editEmbeddedMessage(session, message, 'Failed')).rejects.toThrow('Failed')
  expect(fetch).not.toHaveBeenCalled()
 })
 it('retains the complete image reference without downloading its normalized bytes', async () => {
  const session=setup(), bound=vi.fn()
  window.addEventListener('wangh:workspace-bound',bound,{once:true})
  const workspace={chatId:'chat-1',sessionId:'session-2',root:'/workspace'}
  const fetch=vi.fn(async()=>new Response(JSON.stringify({result:{ok:true},workspace}),{status:200}))
  vi.stubGlobal('fetch',fetch)
  await editEmbeddedMessage(session,message,'Failed')
  const [url,options]=fetch.mock.calls[0] as unknown as [string,RequestInit]
  expect(url).toBe('/api/v1/wanglab/dsh/chats/chat-1/_wangh/edit')
  expect(JSON.parse(String(options.body))).toMatchObject({beforeSeq:7,sessionId:'session-1',content:message.content})
  expect(session.readAttachment).not.toHaveBeenCalled()
  expect((bound.mock.calls[0]![0] as CustomEvent).detail).toEqual({...workspace,replacesSessionId:'session-1'})
 })
 it('does not rebind when the session changed while the edit was in flight', async () => {
  const session=setup(), bound=vi.fn()
  window.addEventListener('wangh:workspace-bound',bound)
  vi.stubGlobal('fetch',vi.fn(async()=>{Object.assign(window,{__DSH_SESSION_ID__:'another'});return new Response(JSON.stringify({result:{ok:true},workspace:{chatId:'chat-1',sessionId:'session-2',root:'/workspace'}}))}))
  await editEmbeddedMessage(session,message,'Failed')
  expect(bound).not.toHaveBeenCalled()
  window.removeEventListener('wangh:workspace-bound',bound)
 })
 it('hands the pending bubble position to the replacement view once', async () => {
  const session=setup()
  const scroller=document.createElement('div'), row=document.createElement('div'), marker=document.createElement('div')
  scroller.dataset.conversationScroll=''
  row.dataset.chatFlowKey='user:7'
  row.dataset.chatTurn='3'
  marker.setAttribute('data-message-replacing','')
  row.append(marker); scroller.append(row); document.body.append(scroller)
  Object.defineProperty(scroller,'clientHeight',{configurable:true,value:600})
  vi.spyOn(scroller,'getBoundingClientRect').mockReturnValue(new DOMRect(0,40,500,600))
  vi.spyOn(row,'getBoundingClientRect').mockReturnValue(new DOMRect(0,260,500,80))
  vi.stubGlobal('fetch',vi.fn(async()=>new Response(JSON.stringify({result:{ok:true},workspace:{chatId:'chat-1',sessionId:'session-2',root:'/workspace'}}))))
  try {
   await editEmbeddedMessage(session,message,'Failed')
   expect(takeEditLanding('session-1')).toBeUndefined()
   expect(takeEditLanding('session-2')).toEqual({offset:220,turn:3})
   expect(takeEditLanding('session-2')).toBeUndefined()
  } finally { scroller.remove(); vi.restoreAllMocks() }
 })
})
