// @vitest-environment jsdom
/** Accepted-text recall through the resident editor, including account and window persistence. */
import { setImmediate } from 'node:timers/promises'
import { Context } from '@deepseek-ai/cordis'
import { fireEvent } from '@testing-library/react'
import { beforeEach, expect, it, onTestFinished, vi } from 'vitest'
import { $getSelection, $isRangeSelection } from 'lexical'
import { SessionInputShell, type SessionInputDeps } from '../src/client/input/facade.ts'
import { registerComposerKeymap } from '../src/client/input/editor/keymap.ts'
import { $selectDetectSpan } from '../src/client/input/editor/span-map.ts'
import { loadPromptHistory, rememberPrompt } from '../src/client/input/prompt-history.ts'
import type { DraftAttachmentId } from '../src/client/contract/input.ts'

beforeEach(() => {
  localStorage.clear()
  vi.stubGlobal('__DSH_STORAGE_NAMESPACE__', 'history-user-a')
  // jsdom has no text geometry; wrapped-line behavior has its own geometry case below.
  const prior = Object.getOwnPropertyDescriptor(Range.prototype, 'getBoundingClientRect')
  Object.defineProperty(Range.prototype, 'getBoundingClientRect', { configurable: true, value: () => new DOMRect() })
  onTestFinished(() => {
    vi.unstubAllGlobals()
    localStorage.clear()
    if (prior) Object.defineProperty(Range.prototype, 'getBoundingClientRect', prior)
    else Reflect.deleteProperty(Range.prototype, 'getBoundingClientRect')
  })
})

function fixture(overrides: Partial<SessionInputDeps> = {}) {
  const ctx = new Context()
  const shell = new SessionInputShell({ actx: ctx,
    defaultSink: async () => ({ kind: 'success' }),
    commandAttachments: { serialize: async () => [], release: () => {}, unsupportedNotice: token => token },
    ...overrides,
  })
  const root = document.createElement('div')
  root.contentEditable = 'true'
  root.tabIndex = 0
  document.body.append(root)
  shell.editor.setRootElement(root)
  const menu = { open: false }
  const off = registerComposerKeymap(shell.editor, {
    arbitrate: () => menu.open ? 'consumed' : 'pass', space: () => false, dismissPopup: () => {},
    canSubmit: () => true, submit: () => shell.submit(), intakeFiles: () => {}, pasteText: text => shell.paste(text),
    recallHistory: direction => shell.recallHistory(direction),
  })
  onTestFinished(() => { off(); shell.dispose(); root.remove(); ctx.fiber.dispose() })
  function select(start: number, end = start) {
    root.focus()
    shell.editor.update(() => { $selectDetectSpan({ start, end }) }, { discrete: true })
  }
  async function key(key: 'ArrowUp' | 'ArrowDown', props: Record<string, boolean> = {}) {
    const event = new KeyboardEvent('keydown', { key, bubbles: true, cancelable: true, ...props })
    root.dispatchEvent(event)
    shell.editor.read(() => {})
    await setImmediate()
    return event.defaultPrevented
  }
  return { shell, root, menu, select, key }
}

it('records accepted text without pasted-file attachments or rejected sends', async () => {
  const pending = Promise.withResolvers<{ kind: 'success' }>()
  const f = fixture({ defaultSink: () => pending.promise })
  f.shell.setDraft('translate with both languages')
  f.shell.addAttachments(['paste.txt' as DraftAttachmentId])
  f.shell.submit()
  expect(loadPromptHistory()).toEqual([])
  pending.resolve({ kind: 'success' })
  await vi.waitFor(() => expect(f.shell.snapshot.draft).toBe(''))
  expect(loadPromptHistory()).toEqual(['translate with both languages'])
  f.select(0)
  await f.key('ArrowUp')
  expect(f.shell.snapshot.draft).toBe('translate with both languages')
  expect(f.shell.snapshot.attachmentIds).toEqual([])

  const rejected = fixture({ defaultSink: async () => ({ kind: 'error', text: 'failed' }) })
  rejected.shell.setDraft('unsent text')
  rejected.shell.submit()
  await vi.waitFor(() => expect(rejected.shell.snapshot.phase).toBe('plain'))
  expect(loadPromptHistory()).toEqual(['translate with both languages'])
})

it('uses first/last lines and restores the complete draft, caret and current attachments', async () => {
  rememberPrompt('older', [])
  rememberPrompt('newer', [])
  const f = fixture()
  const draft = { text: 'first line\nlast line', references: [] }
  f.shell.setDraft(draft)
  f.shell.addAttachments(['current.pdf' as DraftAttachmentId])
  f.select(14)
  expect(await f.key('ArrowUp')).toBe(false)
  expect(f.shell.snapshot.draft).toBe(draft.text)
  f.select(4)
  expect(await f.key('ArrowUp')).toBe(true)
  expect(f.shell.snapshot.draft).toBe('newer')
  await f.key('ArrowUp')
  expect(f.shell.snapshot.draft).toBe('older')
  await f.key('ArrowUp')
  expect(f.shell.snapshot.draft).toBe('older')
  await f.key('ArrowDown')
  expect(f.shell.snapshot.draft).toBe('newer')
  await f.key('ArrowDown')
  expect(f.shell.draftSnapshot).toEqual(draft)
  expect(f.shell.snapshot.attachmentIds).toEqual(['current.pdf'])
  expect(f.shell.caretSpan()).toEqual({ start: 4, end: 4 })
})

it('keeps native movement within recalled multiline text and exits recall after editing', async () => {
  rememberPrompt('a\nb', [])
  const f = fixture()
  f.shell.setDraft('draft')
  f.select(0)
  await f.key('ArrowUp')
  f.select(0)
  expect(await f.key('ArrowDown')).toBe(false)
  f.select(3)
  f.shell.paste(' changed')
  expect(await f.key('ArrowDown')).toBe(false)
  expect(f.shell.snapshot.draft).toBe('a\nb changed')
})

it('preserves selection, modified arrows, completion menus and Chinese composition', async () => {
  rememberPrompt('previous', [])
  const f = fixture()
  f.shell.setDraft('draft')
  f.select(0, 2)
  expect(await f.key('ArrowUp')).toBe(false)
  f.select(0)
  for (const modifier of ['shiftKey', 'ctrlKey', 'metaKey', 'altKey']) {
    expect(await f.key('ArrowUp', { [modifier]: true })).toBe(false)
  }
  f.menu.open = true
  await f.key('ArrowUp')
  expect(f.shell.snapshot.draft).toBe('draft')
  f.menu.open = false
  fireEvent.compositionStart(f.root)
  await f.key('ArrowUp', { isComposing: true })
  fireEvent.compositionEnd(f.root)
  await f.key('ArrowUp')
  expect(f.shell.snapshot.draft).toBe('draft')
})

it('reads other windows on entry while keeping a browsing snapshot and account isolation', async () => {
  vi.stubGlobal('__DSH_STORAGE_NAMESPACE__', 'wangh:user-a:chat-one')
  const first = fixture()
  const second = fixture()
  first.shell.setDraft('saved draft')
  rememberPrompt('from another window', [])
  first.select(0)
  await first.key('ArrowUp')
  expect(first.shell.snapshot.draft).toBe('from another window')
  rememberPrompt('latest from another window', [])
  await first.key('ArrowDown')
  expect(first.shell.snapshot.draft).toBe('saved draft')
  await first.key('ArrowUp')
  expect(first.shell.snapshot.draft).toBe('latest from another window')
  vi.stubGlobal('__DSH_STORAGE_NAMESPACE__', 'wangh:user-a:chat-two')
  second.shell.setDraft('')
  second.select(0)
  await second.key('ArrowUp')
  expect(second.shell.snapshot.draft).toBe('latest from another window')
  vi.stubGlobal('__DSH_STORAGE_NAMESPACE__', 'wangh:user-b:chat-three')
  expect(loadPromptHistory()).toEqual([])
})

it('keeps visual caret movement inside a soft-wrapped line', async () => {
  rememberPrompt('previous', [])
  const f = fixture()
  f.shell.setDraft('soft wrapped text')
  f.select(10)
  const bounds = vi.spyOn(Range.prototype, 'getBoundingClientRect').mockReturnValue(new DOMRect(0, 20, 1, 20))
  const prior = Object.getOwnPropertyDescriptor(Range.prototype, 'getClientRects')
  Object.defineProperty(Range.prototype, 'getClientRects', { configurable: true,
    value: () => [new DOMRect(0, -4, 100, 48), new DOMRect(0, 0, 100, 20), new DOMRect(0, 20, 100, 20)] })
  onTestFinished(() => {
    bounds.mockRestore()
    if (prior) Object.defineProperty(Range.prototype, 'getClientRects', prior)
    else Reflect.deleteProperty(Range.prototype, 'getClientRects')
  })
  expect(await f.key('ArrowUp')).toBe(false)
  bounds.mockReturnValue(new DOMRect(0, 0, 1, 20))
  expect(await f.key('ArrowUp')).toBe(true)
  expect(f.shell.snapshot.draft).toBe('previous')
})

it('retains original structured references when returning to the draft', async () => {
  rememberPrompt('previous', [])
  const f = fixture()
  const draft = { text: 'check @src/a.py', references: [{ source: 'reference', ref: '@src/a.py',
    label: 'a.py', clipboardText: '@src/a.py', offset: 6, length: 9, appearance: 'file' as const }] }
  f.shell.setDraft(draft)
  f.select(3)
  await f.key('ArrowUp')
  await f.key('ArrowDown')
  expect(f.shell.draftSnapshot).toEqual(draft)
  expect(f.shell.editor.getEditorState().read(() => {
    const selection = $getSelection()
    return $isRangeSelection(selection) && selection.isCollapsed()
  })).toBe(true)
})
