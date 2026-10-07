// @vitest-environment jsdom
import type { ComponentProps } from 'react'
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { makeTranslate } from '@deepseek-ai/dsh-client-test-runtime'
import { UserMessageNodeView, isWorkspaceFileContext } from '../src/client/chat/MessageItem.tsx'
import { en } from '../src/client/locale.ts'

afterEach(cleanup)
it('recognizes only exact host context adjacent to its matching native file', () => {
  const file = { type: 'file', attachment: { name: 'paste.txt' } }
  const context = { type: 'text', text: '\n<wangh-workspace-file>{"name":"paste.txt","path":"/workspace/paste.txt"}</wangh-workspace-file>\n' }
  expect(isWorkspaceFileContext(context, file)).toBe(true)
  expect(isWorkspaceFileContext(context, undefined)).toBe(false)
  expect(isWorkspaceFileContext(context, { type: 'file', attachment: { name: 'other.txt' } })).toBe(false)
  expect(isWorkspaceFileContext({ type: 'text', text: '\nWorkspace file: /workspace/paste.txt\n' }, file)).toBe(false)
  expect(isWorkspaceFileContext({ type: 'text', text: 'User text' + context.text }, file)).toBe(false)
})
function mount({ latest = 1, running = false, edit = vi.fn(async () => {}) } = {}) {
  const props = { node: { data: { kind: 'user', seq: 2, content: [{ type: 'text', text: '@notes.txt\nOriginal' }], time: 0 }, location: { kind: 'turn', turn: { turn: 1 } } },
    useSession: (selector: (s: unknown) => unknown) => selector({ running }),
    useChat: (selector: (s: unknown) => unknown) => selector({ timeline: { turnOrder: [latest] } }),
    editMessage: edit, renderMessageImages: () => null, openFile: vi.fn(), openSkill: vi.fn(), t: makeTranslate(en),
  } as unknown as ComponentProps<typeof UserMessageNodeView>
  return { ...render(<UserMessageNodeView {...props} />), edit }
}
describe('restored user message editing', () => {
  it('keeps file references and submits revised text with Ctrl+Enter', async () => {
    const { edit } = mount()
    fireEvent.click(screen.getByRole('button', { name: 'Edit message' }))
    const editor = screen.getByRole('textbox', { name: 'Edit message' })
    expect((editor as HTMLTextAreaElement).value).toBe('Original')
    fireEvent.change(editor, { target: { value: 'Revised' } })
    fireEvent.keyDown(editor, { key: 'Enter', ctrlKey: true })
    await waitFor(() => expect(edit).toHaveBeenCalledWith(expect.objectContaining({ content: [{ type: 'text', text: '@notes.txt\nRevised' }] })))
  })
  it('hides earlier-turn editing and disables the current turn while running', () => {
    const view = mount({ latest: 2 })
    expect(screen.queryByRole('button', { name: 'Edit message' })).toBeNull()
    view.unmount(); mount({ running: true })
    expect((screen.getByRole('button', { name: 'Edit message' }) as HTMLButtonElement).disabled).toBe(true)
  })
  it.each([
    { key: 'Shift', shiftKey: true },
    { key: 'ArrowLeft', shiftKey: true },
    { key: 'Home', shiftKey: true },
    { key: 'Enter', shiftKey: true },
    { key: 'a', ctrlKey: true },
    { key: 'a', metaKey: true },
    { key: 'z', ctrlKey: true },
  ])('keeps native editing and focus inside the message for %j', keys => {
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
  ])('keeps composing and repeated keys from sending or closing edits: %j', keys => {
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
