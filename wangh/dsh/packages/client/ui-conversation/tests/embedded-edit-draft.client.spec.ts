// @vitest-environment jsdom
import { afterEach, expect, it, vi } from 'vitest'
import type { SessionId } from '@deepseek-ai/dsh-session/types'
import { installEmbeddedEditDraft } from '../src/client/embedded-edit-draft.ts'
import { parseStoredDraft } from '../src/client/draft.ts'
import type { DraftReference, DraftSnapshot } from '../src/client/contract/draft-editor.ts'

afterEach(() => {
  for (const key of ['__DSH_EMBEDDED__', '__DSH_SESSION_ID__', '__DSH_WORKSPACE_ROOT__']) Reflect.deleteProperty(window, key)
})

it.each(['wangh:dsh:message-edit-rebind', 'wangh:dsh:workspace-rebind'])('carries the semantic draft and browser files through %s to the matching replacement once', (eventName) => {
  Object.assign(window, { __DSH_EMBEDDED__: true, __DSH_SESSION_ID__: 'old' })
  const content = { draft: { text: 'unsent', references: [] }, files: [new File(['draft'], 'draft.txt')] }
  const restore = vi.fn()
  const capture = vi.fn(() => content)
  const bridge = installEmbeddedEditDraft({ capture, restore })
  window.dispatchEvent(new CustomEvent(eventName, { detail: { sourceSessionId: 'old', sessionId: 'new' } }))
  window.dispatchEvent(new CustomEvent('wangh:dsh:workspace-rebind', { detail: { sourceSessionId: 'old', sessionId: 'new' } }))
  expect(capture).toHaveBeenCalledOnce()
  Object.assign(window, { __DSH_SESSION_ID__: 'new' })
  bridge.restore('unrelated' as SessionId)
  expect(restore).not.toHaveBeenCalled()
  bridge.restore('new' as SessionId)
  bridge.restore('new' as SessionId)
  expect(restore).toHaveBeenCalledExactlyOnceWith('new', content)
  bridge.dispose()
})

it('refuses draft capture from a stale session', () => {
  Object.assign(window, { __DSH_EMBEDDED__: true, __DSH_SESSION_ID__: 'current' })
  const capture = vi.fn(), restore = vi.fn()
  const bridge = installEmbeddedEditDraft({ capture, restore })
  window.dispatchEvent(new CustomEvent('wangh:dsh:message-edit-rebind', { detail: { sourceSessionId: 'old', sessionId: 'new' } }))
  bridge.restore('new' as SessionId)
  expect(capture).not.toHaveBeenCalled()
  expect(restore).not.toHaveBeenCalled()
  bridge.dispose()
})

it('consumes the carried attachments before restore synchronously republishes the Session', () => {
  Object.assign(window, { __DSH_EMBEDDED__: true, __DSH_SESSION_ID__: 'old' })
  const content = { draft: { text: 'unsent', references: [] }, files: [new File(['draft'], 'draft.txt')] }
  const restore = vi.fn(() => {
    if (restore.mock.calls.length === 1) bridge.restore('new' as SessionId)
  })
  const bridge = installEmbeddedEditDraft({ capture: () => content, restore })
  window.dispatchEvent(new CustomEvent('wangh:dsh:workspace-rebind', { detail: { sourceSessionId: 'old', sessionId: 'new' } }))
  Object.assign(window, { __DSH_SESSION_ID__: 'new' })
  bridge.restore('new' as SessionId)
  expect(restore).toHaveBeenCalledExactlyOnceWith('new', content)
  bridge.dispose()
})

it.each(['wangh:dsh:workspace-rebind', 'wangh:dsh:message-edit-rebind'])('keeps file reference origins through %s without rewriting plain text or other references', (eventName) => {
  Object.assign(window, { __DSH_EMBEDDED__: true, __DSH_SESSION_ID__: 'old', __DSH_WORKSPACE_ROOT__: '/old workspace' })
  const values = [
    { source: 'reference', ref: '@notes.txt', clipboardText: '@notes.txt', appearance: 'file' as const, label: 'notes.txt' },
    { source: 'reference', ref: '@"a b.txt"', clipboardText: '@"a b.txt"', appearance: 'file' as const, label: 'a b.txt' },
    { source: 'reference', ref: '@reports/', clipboardText: '@reports/', appearance: 'folder' as const, label: 'reports/' },
    { source: 'reference', ref: '@"reports 2026/', clipboardText: '@"reports 2026/', appearance: 'folder' as const, label: 'reports 2026/' },
    { source: 'reference', ref: '@session-id', clipboardText: '@Session display', appearance: 'session' as const, label: 'Session display' },
    { source: 'skill', ref: 'skill-id', clipboardText: '/skill', label: 'Skill' },
    { source: 'reference', ref: '@"/absolute/other file.txt"', clipboardText: '@"/absolute/other file.txt"', appearance: 'file' as const, label: 'other file.txt' },
  ]
  let text = 'plain @notes.txt '
  const references: DraftReference[] = values.map(value => {
    const reference = { ...value, offset: text.length, length: value.clipboardText.length }
    text += `${value.clipboardText} `
    return reference
  })
  const draft: DraftSnapshot = { text, references }
  const files = [new File(['draft'], 'upload.txt')]
  const restore = vi.fn()
  const bridge = installEmbeddedEditDraft({ capture: () => ({ draft, files }), restore })
  window.dispatchEvent(new CustomEvent(eventName, { detail: { sourceSessionId: 'old', sessionId: 'new' } }))
  Object.assign(window, { __DSH_SESSION_ID__: 'new', __DSH_WORKSPACE_ROOT__: '/new workspace' })
  bridge.restore('new' as SessionId)
  const carried = restore.mock.calls[0]![1] as { draft: DraftSnapshot; files: readonly File[] }
  expect(carried.files).toBe(files)
  expect(carried.draft.text.startsWith('plain @notes.txt ')).toBe(true)
  expect(parseStoredDraft(carried.draft)).toEqual(carried.draft)
  expect(carried.draft.references.map(reference => reference.ref)).toEqual(eventName === 'wangh:dsh:workspace-rebind' ? [
    '@"/old workspace/notes.txt"', '@"/old workspace/a b.txt"', '@"/old workspace/reports/', '@"/old workspace/reports 2026/',
    '@session-id', 'skill-id', '@"/absolute/other file.txt"',
  ] : values.map(value => value.ref))
  expect(carried.draft.references.map(reference => reference.label)).toEqual(values.map(value => value.label))
  expect(draft.text).toBe(text)
  bridge.dispose()
})

it('resolves Windows file references against the previous workspace only', () => {
  Object.assign(window, { __DSH_EMBEDDED__: true, __DSH_SESSION_ID__: 'old', __DSH_WORKSPACE_ROOT__: 'C:\\old' })
  const draft = { text: '@notes.txt', references: [{ source: 'reference', ref: '@notes.txt', clipboardText: '@notes.txt',
    appearance: 'file' as const, label: 'notes.txt', offset: 0, length: 10 }] }
  const restore = vi.fn()
  const bridge = installEmbeddedEditDraft({ capture: () => ({ draft, files: [] }), restore })
  window.dispatchEvent(new CustomEvent('wangh:dsh:workspace-rebind', { detail: { sourceSessionId: 'old', sessionId: 'new' } }))
  bridge.restore('new' as SessionId)
  expect(restore.mock.calls[0]![1].draft.text).toBe('@C:\\old\\notes.txt')
  expect(parseStoredDraft(restore.mock.calls[0]![1].draft)).toEqual(restore.mock.calls[0]![1].draft)
  bridge.dispose()
})
