// @vitest-environment jsdom
import type { ComponentProps } from 'react'
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { createUserContentFixture } from './user-content-component-fixture.tsx'
import type { UserContentInput } from '../src/client/contract/slots.ts'
import { makeTranslate } from '@deepseek-ai/dsh-client-test-runtime'
import { brandString } from '@deepseek-ai/dsh-brand'
import type { AttachmentIdType } from '@deepseek-ai/dsh-attachment'
import type { UserMessageNode } from '../src/client/contract/snapshot.ts'
import { UserMessageNodeView, isReferencedConversationContext, isWorkspaceFileContext } from '../src/client/chat/MessageItem.tsx'
import { en } from '../src/client/locale.ts'

afterEach(cleanup)
it('recognizes only the standalone transcript of a referenced conversation', () => {
  const transcript = '\n<wangh-referenced-conversation>{"title": "Plan"}\nuser: budget\n\nassistant: 5k\n</wangh-referenced-conversation>\n'
  expect(isReferencedConversationContext({ type: 'text', text: transcript })).toBe(true)
  expect(isReferencedConversationContext({ type: 'text', text: 'See @Plan' + transcript })).toBe(false)
  expect(isReferencedConversationContext({ type: 'image', text: transcript })).toBe(false)
})

it('recognizes only exact host context adjacent to its matching native file', () => {
  const file = { type: 'file', attachment: { name: 'paste.txt' } }
  const context = { type: 'text', text: '\n<wangh-workspace-file>{"name":"paste.txt","path":"/workspace/paste.txt"}</wangh-workspace-file>\n' }
  expect(isWorkspaceFileContext(context, file)).toBe(true)
  expect(isWorkspaceFileContext({ type: 'text', text: '\n<wangh-workspace-file>{"name":"paste.txt","path":"/workspace/paste (1).txt"}</wangh-workspace-file>\n' }, file)).toBe(true)
  expect(isWorkspaceFileContext(context, undefined)).toBe(false)
  expect(isWorkspaceFileContext(context, { type: 'file', attachment: { name: 'other.txt' } })).toBe(false)
  expect(isWorkspaceFileContext(context, { type: 'image', attachment: { name: 'paste.txt' } })).toBe(true)
  expect(isWorkspaceFileContext(context, { type: 'image', attachment: { name: 'other.png' } })).toBe(false)
  expect(isWorkspaceFileContext(context, { type: 'image', attachment: {} })).toBe(false)
  expect(isWorkspaceFileContext({ type: 'text', text: '\nWorkspace file: /workspace/paste.txt\n' }, file)).toBe(false)
  expect(isWorkspaceFileContext({ type: 'text', text: 'User text' + context.text }, file)).toBe(false)
})
function mount({ latest = 1, running = false, latestStatus = 'open', kind = 'user', edit = vi.fn(async () => {}), openAttachment = vi.fn(), content = [{ type: 'text', text: '@notes.txt\nOriginal' }] as UserMessageNode['content'] } = {}) {
  const renderUserContent = createUserContentFixture({ openFile: vi.fn(), openSkill: vi.fn() })
  const t = makeTranslate(en)
  const props = { renderSlotChain: (_key: string, _owner: object, options?: { fallback?: React.ReactNode }) => options?.fallback ?? null,
    renderFactorySlot: (name: string, input: object) => {
      if (name !== 'conversation.chat.user.content') throw new Error(`Unexpected Factory: ${name}`)
      return renderUserContent(input as UserContentInput, () => null, t, openAttachment)
    },
    renderSlot: () => null,
    loadImage: vi.fn(async () => ''), node: { kind, data: { kind, messageId: 'original', seq: 2, content, time: 0 }, location: { kind: 'turn', turn: { turn: 1 } } },
    useSession: (selector: (s: unknown) => unknown) => selector({ running }),
    useChat: (selector: (s: unknown) => unknown) => selector({ timeline: { turnOrder: [latest], turns: new Map([[latest, { turn: latest, status: latestStatus }]]) } }),
    editMessage: edit, openAttachment, renderMessageImages: () => null, openFile: vi.fn(), openSkill: vi.fn(), t: makeTranslate(en),
  } as unknown as ComponentProps<typeof UserMessageNodeView>
  return { ...render(<UserMessageNodeView {...props} />), edit, openAttachment }
}
describe('restored user message editing', () => {
  const file = { type: 'file', attachment: { attachmentId: brandString<AttachmentIdType>('sha256:' + 'a'.repeat(64)), name: 'paste.txt', bytes: 33_000 } } satisfies UserMessageNode['content'][number]
  it('previews a sent file through a native button using its immutable identity', () => {
    const { openAttachment, edit } = mount({ content: [file, { type: 'text', text: 'Read this' }] })
    const card = screen.getByRole('button', { name: /paste.txt/ })
    fireEvent.click(card)
    expect(openAttachment).toHaveBeenCalledWith(file.attachment)
    expect(edit).not.toHaveBeenCalled()
    expect(card.tagName).toBe('BUTTON')
    expect((card as HTMLButtonElement).disabled).toBe(false)
  })
  const workspace = { type: 'text', text: '\n<wangh-workspace-file>{"name":"paste.txt","path":"/workspace/paste.txt"}</wangh-workspace-file>\n' } satisfies UserMessageNode['content'][number]
  it('labels repeated upload names with their committed workspace names and retains each upload identity', () => {
    const next = { ...file, attachment: { ...file.attachment, attachmentId: brandString<AttachmentIdType>('sha256:' + 'c'.repeat(64)) } }
    const firstPath = { ...workspace, text: workspace.text.replace('/workspace/paste.txt', '/workspace/paste (3).txt') }
    const nextPath = { ...workspace, text: workspace.text.replace('/workspace/paste.txt', '/workspace/nested/paste (4).txt') }
    const { openAttachment, container } = mount({ content: [file, firstPath, next, nextPath, { type: 'text', text: 'Read both' }] })
    const firstCard = screen.getByRole('button', { name: /paste \(3\).txt/ })
    const nextCard = screen.getByRole('button', { name: /paste \(4\).txt/ })
    expect(firstCard.title).toBe('paste (3).txt')
    expect(nextCard.title).toBe('paste (4).txt')
    expect(container.textContent).not.toContain('/workspace/')
    expect(container.textContent).not.toContain('wangh-workspace-file')
    fireEvent.click(firstCard)
    fireEvent.click(nextCard)
    expect(openAttachment.mock.calls).toEqual([[file.attachment], [next.attachment]])
  })
  it('keeps the workspace label while editing without renaming the retained attachment reference', async () => {
    const context = { ...workspace, text: workspace.text.replace('/workspace/paste.txt', '/workspace/paste (5).txt') }
    const { edit } = mount({ content: [file, context, { type: 'text', text: 'Translate' }] })
    fireEvent.click(screen.getByRole('button', { name: 'Edit message' }))
    expect(screen.getByText('paste (5).txt')).toBeTruthy()
    fireEvent.change(screen.getByRole('textbox', { name: 'Edit message' }), { target: { value: 'Translate again' } })
    fireEvent.keyDown(screen.getByRole('textbox', { name: 'Edit message' }), { key: 'Enter', ctrlKey: true })
    await waitFor(() => {
      expect(edit).toHaveBeenCalledWith(expect.objectContaining({
        content: [file, { type: 'text', text: 'Translate again' }],
      }))
    })
  })
  it('does not use an unrelated context block to rename an upload card', () => {
    const context = { ...workspace, text: workspace.text.replace('"name":"paste.txt"', '"name":"other.txt"') }
    mount({ content: [file, context] })
    expect(screen.getByRole('button', { name: /paste.txt/ }).title).toBe('paste.txt')
  })
  it('keeps the image and user text while concealing its tool-only workspace path', async () => {
    const image = { type: 'image', attachment: { attachmentId: brandString<AttachmentIdType>('sha256:' + 'b'.repeat(64)),
      name: 'image.png', mediaType: 'image/png', bytes: 128, width: 36, height: 183 } } satisfies UserMessageNode['content'][number]
    const imageContext = { type: 'text', text: '\n<wangh-workspace-file>{"name":"image.png","path":"/workspace/image.png"}</wangh-workspace-file>\n' } satisfies UserMessageNode['content'][number]
    const { edit, container } = mount({ content: [image, imageContext, { type: 'text', text: 'Extract text' }] })
    expect(screen.getByText('Extract text')).toBeTruthy()
    expect(container.textContent).not.toContain('/workspace/image.png')
    expect(container.textContent).not.toContain('wangh-workspace-file')
    fireEvent.click(screen.getByRole('button', { name: 'Edit message' }))
    const editor = screen.getByRole('textbox', { name: 'Edit message' })
    expect((editor as HTMLTextAreaElement).value).toBe('Extract text')
    fireEvent.change(editor, { target: { value: 'Rotate and extract text' } })
    fireEvent.keyDown(editor, { key: 'Enter', ctrlKey: true })
    await waitFor(() => expect(edit).toHaveBeenCalledWith(expect.objectContaining({
      content: [image, { type: 'text', text: 'Rotate and extract text' }],
    })))
  })
  it('edits the latest uploaded-file message and keeps its original file card', async () => {
    const { edit } = mount({ content: [file, workspace, { type: 'text', text: 'Translate' }] })
    fireEvent.click(screen.getByRole('button', { name: 'Edit message' }))
    const editor = screen.getByRole('textbox', { name: 'Edit message' })
    expect((editor as HTMLTextAreaElement).value).toBe('Translate')
    expect(screen.getByText('paste.txt')).toBeTruthy()
    fireEvent.change(editor, { target: { value: 'Translate into Chinese' } })
    fireEvent.keyDown(editor, { key: 'Enter', ctrlKey: true })
    await waitFor(() => expect(edit).toHaveBeenCalledWith(expect.objectContaining({
      content: [file, { type: 'text', text: 'Translate into Chinese' }],
    })))
  })
  it('cancels an attachment edit without changing the message or sending its file', () => {
    const { edit } = mount({ content: [file, workspace, { type: 'text', text: 'Translate' }] })
    fireEvent.click(screen.getByRole('button', { name: 'Edit message' }))
    fireEvent.change(screen.getByRole('textbox', { name: 'Edit message' }), { target: { value: 'Abandoned' } })
    fireEvent.keyDown(screen.getByRole('textbox', { name: 'Edit message' }), { key: 'Escape' })
    expect(screen.queryByRole('textbox', { name: 'Edit message' })).toBeNull()
    expect(screen.getByText('paste.txt')).toBeTruthy()
    expect(screen.getByText('Translate')).toBeTruthy()
    expect(edit).not.toHaveBeenCalled()
  })
  it('keeps file references and submits revised text with Ctrl+Enter', async () => {
    const { edit } = mount()
    fireEvent.click(screen.getByRole('button', { name: 'Edit message' }))
    const editor = screen.getByRole('textbox', { name: 'Edit message' })
    expect((editor as HTMLTextAreaElement).value).toBe('Original')
    fireEvent.change(editor, { target: { value: 'Revised' } })
    fireEvent.keyDown(editor, { key: 'Enter', ctrlKey: true })
    await waitFor(() => expect(edit).toHaveBeenCalledWith(expect.objectContaining({ content: [{ type: 'text', text: '@notes.txt\nRevised' }] })))
  })
  it('keeps the revised bubble after acceptance instead of restoring the original text', async () => {
    const { container, edit } = mount()
    fireEvent.click(screen.getByRole('button', { name: 'Edit message' }))
    fireEvent.change(screen.getByRole('textbox', { name: 'Edit message' }), { target: { value: 'Revised' } })
    fireEvent.click(screen.getByRole('button', { name: en['message.send'] }))
    await waitFor(() => expect(edit).toHaveBeenCalled())
    await Promise.resolve()
    expect(container.querySelector('[data-message-replacing]')?.textContent).toContain('Revised')
    expect(container.textContent).not.toContain('Original')
  })
  it('returns to the editor with the error when the edit is refused', async () => {
    mount({ edit: vi.fn(async () => { throw new Error('Refused') }) })
    fireEvent.click(screen.getByRole('button', { name: 'Edit message' }))
    fireEvent.change(screen.getByRole('textbox', { name: 'Edit message' }), { target: { value: 'Revised' } })
    fireEvent.click(screen.getByRole('button', { name: en['message.send'] }))
    expect((await screen.findByRole('alert')).textContent).toBe('Refused')
    expect((screen.getByRole('textbox', { name: 'Edit message' }) as HTMLTextAreaElement).value).toBe('Revised')
  })
  it.each(['user', 'steering'])('keeps earlier %s rows out of the inline editor', kind => {
    mount({ latest: 3, latestStatus: 'closed', kind })
    expect(screen.queryByRole('button', { name: 'Edit message' })).toBeNull()
  })
  it('lets users edit while a reply is running but defers sending until it ends', () => {
    const { edit } = mount({ running: true })
    fireEvent.click(screen.getByRole('button', { name: 'Edit message' }))
    const editor = screen.getByRole('textbox', { name: 'Edit message' })
    fireEvent.change(editor, { target: { value: 'Revised' } })
    expect(screen.getByRole('status').textContent).toBe(en['message.editBusy'])
    expect((screen.getByRole('button', { name: en['message.send'] }) as HTMLButtonElement).disabled).toBe(true)
    fireEvent.keyDown(editor, { key: 'Enter', ctrlKey: true })
    expect(edit).not.toHaveBeenCalled()
    fireEvent.click(screen.getByRole('button', { name: en['message.cancelEdit'] }))
    expect(screen.getByText('Original')).toBeTruthy()
  })
  it('allows editing once the latest turn closed even if the running relay is late', () => {
    mount({ running: true, latestStatus: 'closed' })
    expect((screen.getByRole('button', { name: 'Edit message' }) as HTMLButtonElement).disabled).toBe(false)
  })
  it.each([
    { key: 'Shift', shiftKey: true },
    { key: 'ArrowLeft', shiftKey: true },
    { key: 'Home', shiftKey: true },
    { key: 'Enter', shiftKey: true },
    { key: 'a', ctrlKey: true },
    { key: 'a', metaKey: true },
    { key: 'z', ctrlKey: true },
  ])('keeps native editing and focus inside the message for %j', (keys) => {
    const { edit } = mount()
    fireEvent.click(screen.getByRole('button', { name: 'Edit message' }))
    const editor = screen.getByRole('textbox', { name: 'Edit message' })
    const globalShortcut = vi.fn()
    document.addEventListener('keydown', globalShortcut)
    try {
      const event = new KeyboardEvent('keydown', { ...keys, bubbles: true, cancelable: true })
      fireEvent(editor, event)
      expect(event.defaultPrevented).toBe(false)
      expect(globalShortcut).not.toHaveBeenCalled()
      expect(document.activeElement).toBe(editor)
      expect(edit).not.toHaveBeenCalled()
    } finally {
      document.removeEventListener('keydown', globalShortcut)
    }
  })
  it.each([
    { key: 'Enter', ctrlKey: true, isComposing: true },
    { key: 'Enter', metaKey: true, keyCode: 229 },
    { key: 'Escape', isComposing: true },
    { key: 'Enter', ctrlKey: true, repeat: true },
  ])('keeps composing and repeated keys from sending or closing edits: %j', (keys) => {
    const { edit } = mount()
    fireEvent.click(screen.getByRole('button', { name: 'Edit message' }))
    const editor = screen.getByRole('textbox', { name: 'Edit message' })
    fireEvent.keyDown(editor, keys)
    expect(screen.getByRole('textbox', { name: 'Edit message' })).toBe(editor)
    expect(edit).not.toHaveBeenCalled()
  })
  it('cancels only this edit on Escape', () => {
    const { edit } = mount()
    fireEvent.click(screen.getByRole('button', { name: 'Edit message' }))
    fireEvent.keyDown(screen.getByRole('textbox', { name: 'Edit message' }), { key: 'Escape' })
    expect(screen.queryByRole('textbox', { name: 'Edit message' })).toBeNull()
    expect(edit).not.toHaveBeenCalled()
  })
})
