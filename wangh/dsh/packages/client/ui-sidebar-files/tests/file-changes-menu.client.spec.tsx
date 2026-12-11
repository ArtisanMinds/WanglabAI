// @vitest-environment jsdom
import { act, cleanup, fireEvent, render, waitFor } from '@testing-library/react'
import { beforeEach, afterEach, expect, it, vi } from 'vitest'
import { makeTranslate } from '@deepseek-ai/dsh-client-test-runtime'
import { FileChangesMenu } from '../src/client/FileChangesMenu.tsx'
import { en, zh } from '../src/client/locales.ts'
import type { WorkspaceEdit } from '@deepseek-ai/dsh-client-ui-primitives/client'
import type { FilesTreeState } from '../src/client/store.ts'

const state: FilesTreeState = { root: '/work', levels: {}, expanded: [], autoRefresh: true, sort: { key: 'name', direction: 'asc' } }

beforeEach(() => { vi.stubGlobal('matchMedia', () => ({ matches: true, addEventListener() {}, removeEventListener() {} })) })

afterEach(() => { cleanup(); vi.unstubAllGlobals() })

it.each([zh, en])('shows available changes and distinguishes missing history from preview limits', (dictionary) => {
  const openFile = vi.fn()
  const back = vi.fn()
  const changes: WorkspaceEdit[] = [
    { id: 'recent', time: 4, path: 'draw_cat.py', source: 'manual', diffs: [
      { path: 'draw_cat.py', oldText: 'colour = "red"', newText: 'colour = "tan"' },
    ] },
    { id: 'old', time: 1, path: 'draw_cat.py', source: 'tool' },
    { id: 'large', time: 2, path: 'draw_cat.py', source: 'manual', previewOmission: 'size-limit' },
    { id: 'complex', time: 3, path: 'draw_cat.py', source: 'manual', previewOmission: 'comparison-limit' },
  ]
  const view = render(<FileChangesMenu useFileChanges={select => select(changes)} state={state}
    compareFiles={vi.fn()} openFile={openFile} back={back} t={makeTranslate(dictionary)} />)
  expect(view.queryByRole('dialog')).toBeNull()
  expect(view.getByText('colour = "red"')).toBeTruthy()
  expect(view.getByText('colour = "tan"')).toBeTruthy()
  expect(view.getByText(dictionary['file.diffUnavailable'])).toBeTruthy()
  expect(view.getByText(dictionary['file.diffTooLarge'])).toBeTruthy()
  expect(view.getByText(dictionary['file.diffComparisonLimit'])).toBeTruthy()
  expect(view.getByText(dictionary['file.modelEdit'])).toBeTruthy()
  fireEvent.click(view.getAllByRole('button', { name: dictionary['file.openChanged'] })[1]!)
  expect(openFile).toHaveBeenCalledWith('/work/draw_cat.py')
  const backButton = view.getByRole('button', { name: dictionary['file.backToFiles'] })
  expect(backButton.parentElement?.firstElementChild).toBe(view.getByRole('tablist'))
  expect(backButton.parentElement?.lastElementChild).toBe(backButton)
  fireEvent.click(backButton)
  expect(back).toHaveBeenCalledOnce()
})

it('groups absolute and relative targets, keeps filename tails visible, and reuses shared directory titles without rewriting open paths', () => {
  const path = '/work/.folder-files/.conversation-files/hash-id/report_with_a_long_distinctive_filename.md'
  const changes: WorkspaceEdit[] = [
    { id: 'absolute', time: 2, path, diffs: [{ path, oldText: 'before', newText: 'after' }] },
    { id: 'relative', time: 1, path: '.folder-files/.conversation-files/hash-id/./report_with_a_long_distinctive_filename.md' },
  ]
  const shared: FilesTreeState = { ...state, levels: { '/work': { kind: 'ready', level: { truncated: false,
    entries: [{ name: 'Previous conversation', path: '.folder-files/.conversation-files/hash-id',
      absolute_path: '/store/.folder/uuid', type: 'directory', shared: true }] } } } }
  const openFile = vi.fn()
  const view = render(<FileChangesMenu useFileChanges={select => select(changes)} state={shared}
    compareFiles={vi.fn()} openFile={openFile} back={vi.fn()} t={makeTranslate(en)} />)
  expect(view.getAllByRole('button', { pressed: true })).toHaveLength(1)
  expect(view.container.textContent).toContain('report_with_a_long_distinctive_filename.md')
  expect(view.container.textContent).toContain('Previous conversation')
  expect(view.container.textContent).not.toContain('hash-id')
  expect(view.container.textContent).not.toContain('/work')
  fireEvent.click(view.getAllByRole('button', { name: en['file.openChanged'] })[0]!)
  expect(openFile).toHaveBeenCalledWith(path)
  expect(changes[0]?.diffs?.[0]?.path).toBe(path)
  fireEvent.click(view.getByRole('tab', { name: en['file.compare'] }))
  expect(view.getByRole('button', { name: /^Original file/u }).textContent).toContain('Previous conversation/report_with_a_long_distinctive_filename.md')
  expect(view.getByRole('button', { name: /^Revised file/u })).toBeTruthy()
})

it('keeps equal filenames in distinct labeled directories separate and conceals unloaded legacy storage identities', () => {
  const changes: WorkspaceEdit[] = [
    { id: 'a', time: 3, path: '/work/a/report.md' },
    { id: 'b', time: 2, path: '/work/b/report.md' },
    { id: 'legacy', time: 1, path: '/work/.folders/00000000-1111-4222-8333-444444444444/摘要_修订稿.md' },
  ]
  const labeled: FilesTreeState = { ...state, levels: { '/work': { kind: 'ready', level: { truncated: false, entries: [
    { name: 'First conversation', type: 'directory', path: 'a' },
    { name: 'Second conversation', type: 'directory', path: 'b' },
  ] } } } }
  const view = render(<FileChangesMenu useFileChanges={select => select(changes)} state={labeled}
    compareFiles={vi.fn()} openFile={vi.fn()} back={vi.fn()} t={makeTranslate(en)} />)
  expect(view.getByRole('button', { name: 'First conversation/report.md' })).toBeTruthy()
  expect(view.getByRole('button', { name: 'Second conversation/report.md' })).toBeTruthy()
  expect(view.getByRole('button', { name: 'Shared files/摘要_修订稿.md' })).toBeTruthy()
  expect(view.container.innerHTML).not.toContain('00000000-1111-4222-8333-444444444444')
  expect(view.container.textContent).not.toContain('.folders')
})

it.each([zh, en])('keeps selected-file comparisons cancelable, supports form submission, and aborts when returning', (dictionary) => {
  const signals: AbortSignal[] = []
  const changes: WorkspaceEdit[] = [{ id: 'file', time: 1, path: 'original.md' }]
  const compareFiles = vi.fn((_original: string, _revised: string, _whitespace: boolean, signal: AbortSignal) => {
    signals.push(signal)
    return new Promise<never>(() => {})
  })
  const comparisonState: FilesTreeState = { ...state, levels: { '/work': { kind: 'ready', level: { truncated: false,
    entries: [{ name: 'original.md', type: 'file' }, { name: 'revised.md', type: 'file' }] } } } }
  const view = render(<FileChangesMenu useFileChanges={select => select(changes)} state={comparisonState}
    compareFiles={compareFiles} openFile={vi.fn()}
    back={() => { view.unmount() }} t={makeTranslate(dictionary)} />)
  fireEvent.click(view.getByRole('tab', { name: dictionary['file.compare'] }))
  expect(view.queryByRole('textbox')).toBeNull()
  expect(view.container.querySelector('datalist')).toBeNull()
  fireEvent.click(view.container.querySelector('[data-file-comparison-picker="revised"]')!)
  fireEvent.click(view.getByRole('menuitem', { name: 'revised.md' }))
  fireEvent.click(view.getByRole('button', { name: dictionary['file.compare'] }))
  expect(compareFiles).toHaveBeenCalledWith('original.md', '/work/revised.md', false, expect.any(AbortSignal))
  expect(fireEvent.click(view.getByRole('button', { name: dictionary['file.cancel'] }))).toBe(false)
  expect(signals[0]?.aborted).toBe(true)
  expect(compareFiles).toHaveBeenCalledTimes(1)
  fireEvent.submit(view.getByRole('button', { name: dictionary['file.compare'] }).closest('form')!)
  expect(compareFiles).toHaveBeenCalledTimes(2)
  fireEvent.click(view.getByRole('button', { name: dictionary['file.backToFiles'] }))
  expect(signals[1]?.aborted).toBe(true)
})

it('shows only current-folder choices across a different native cwd and sends original addresses after a live rename', async () => {
  const root = '/home/user/workspace/.wangh/chats/internal-chat-id'
  const folderRoot = '/home/user/workspace/.folders/00000000-1111-4222-8333-444444444444'
  const original = `${folderRoot}/draft/report.md`
  const revised = `${folderRoot}/review/report.md`
  const other = '/home/user/workspace/.folders/another-uuid/report.md'
  const workspace = { root, label: 'patent', folderId: 'folder', folderRoot, scope: 'scope' }
  const changes: WorkspaceEdit[] = [{ id: 'legacy', time: 1, path: original }, { id: 'outside', time: 2, path: other }]
  const bound: FilesTreeState = { ...state, root, levels: {
    [root]: { kind: 'ready', level: { truncated: false, entries: [
      { name: 'draft', type: 'directory', path: '.folder-files/draft' },
      { name: 'review', type: 'directory', path: '.folder-files/review' },
      { name: 'report.md', type: 'file', path: other, absolute_path: other },
    ] } },
    [`${root}/.folder-files/review`]: { kind: 'ready', level: { truncated: false, entries: [
      { name: 'report.md', type: 'file', path: '.folder-files/review/report.md', absolute_path: revised },
    ] } },
  } }
  const compareFiles = vi.fn(async () => ({ original: { name: original, notices: [] }, revised: { name: revised, notices: [] },
    additions: 0, deletions: 0, hunks: [] }))
  const props = { useFileChanges: <T,>(select: (value: WorkspaceEdit[]) => T) => select(changes),
    state: bound, embedded: true, workspace, compareFiles, openFile: vi.fn(), back: vi.fn(), t: makeTranslate(en) }
  const view = render(<FileChangesMenu {...props} />)
  expect(view.getByRole('button', { name: 'patent/draft/report.md' })).toBeTruthy()
  expect(view.container.textContent).not.toContain('home/user')
  fireEvent.click(view.getByRole('tab', { name: en['file.compare'] }))
  fireEvent.click(view.container.querySelector('[data-file-comparison-picker="revised"]')!)
  expect(view.getAllByRole('menuitem').map(item => item.textContent)).toEqual(['draft/report.md', 'review/report.md'])
  expect(view.baseElement.innerHTML).not.toMatch(/home\/user|00000000|internal-chat-id|another-uuid/u)
  fireEvent.click(view.getByRole('menuitem', { name: 'review/report.md' }))
  view.rerender(<FileChangesMenu {...props} workspace={{ ...workspace, label: 'patent-renamed' }} />)
  expect(view.container.querySelector('[data-file-comparison-picker="original"]')?.textContent).toBe('draft/report.md')
  expect(view.container.querySelector('[data-file-comparison-picker="revised"]')?.textContent).toBe('review/report.md')
  fireEvent.click(view.getByRole('button', { name: en['file.compare'] }))
  await waitFor(() => { expect(view.getByText(en['file.compareIdentical'])).toBeTruthy() })
  expect(compareFiles).toHaveBeenCalledWith(original, revised, false, expect.any(AbortSignal))
  expect(view.container.textContent).toContain('draft/report.md → review/report.md')
  expect(view.container.innerHTML).not.toMatch(/home\/user|00000000|internal-chat-id|another-uuid/u)
})

it('leaves unknown out-of-scope history unselected instead of matching its filename', () => {
  const workspace = { root: '/work', label: 'patent', scope: 'scope', folderId: 'folder', folderRoot: '/folder' }
  const changes: WorkspaceEdit[] = [{ id: 'outside', time: 1, path: '/other-folder/report.md' }]
  const bound: FilesTreeState = { ...state, levels: { '/work': { kind: 'ready', level: { truncated: false, entries: [
    { name: 'report.md', type: 'file', path: '.folder-files/report.md', absolute_path: '/folder/report.md' },
  ] } } } }
  const view = render(<FileChangesMenu useFileChanges={select => select(changes)} state={bound} embedded workspace={workspace}
    compareFiles={vi.fn()} openFile={vi.fn()} back={vi.fn()} t={makeTranslate(en)} />)
  fireEvent.click(view.getByRole('tab', { name: en['file.compare'] }))
  expect(view.container.querySelector('[data-file-comparison-picker="original"]')?.textContent).toBe(en['file.chooseFile'])
  expect(view.getByRole('button', { name: en['file.compare'] }).hasAttribute('disabled')).toBe(true)
  fireEvent.click(view.container.querySelector('[data-file-comparison-picker="original"]')!)
  expect(view.getAllByRole('menuitem').map(item => item.textContent)).toEqual(['report.md'])
})

it.each([zh, en])('retains complete relative long names for selection, menu and result access and tooltips', async (dictionary) => {
  const name = '基于局部引导采样的机械臂避障轨迹生成方法_交底书原稿😀.md'
  const original = `/folder/draft/${name}`
  const revised = `/folder/review/${name}`
  const changes: WorkspaceEdit[] = [{ id: 'long', time: 1, path: original }]
  const bound: FilesTreeState = { ...state, levels: {
    '/work': { kind: 'ready', level: { truncated: false, entries: [
      { name: 'draft', type: 'directory', path: '.folder-files/draft' },
      { name: 'review', type: 'directory', path: '.folder-files/review' },
    ] } },
    '/work/.folder-files/review': { kind: 'ready', level: { truncated: false, entries: [
      { name, type: 'file', path: `.folder-files/review/${name}`, absolute_path: revised },
    ] } },
  } }
  const compareFiles = vi.fn(async () => ({ original: { name: original, notices: [] }, revised: { name: revised, notices: [] },
    additions: 0, deletions: 0, hunks: [] }))
  const view = render(<FileChangesMenu useFileChanges={select => select(changes)} state={bound} embedded
    workspace={{ root: '/work', label: 'patent', folderId: 'folder', folderRoot: '/folder', scope: 'scope' }}
    compareFiles={compareFiles} openFile={vi.fn()} back={vi.fn()} t={makeTranslate(dictionary)} />)
  fireEvent.click(view.getByRole('tab', { name: dictionary['file.compare'] }))
  const originalPicker = view.getByRole('button', { name: `${dictionary['file.original']} draft/${name}` })
  expect(originalPicker.textContent).toBe(`draft/${name}`)
  fireEvent.pointerEnter(originalPicker, { pointerType: 'mouse' })
  expect(view.baseElement.querySelector('[role="tooltip"]')?.textContent).toBe(`draft/${name}`)
  fireEvent.pointerLeave(originalPicker)
  fireEvent.click(view.container.querySelector('[data-file-comparison-picker="revised"]')!)
  const option = view.getByRole('menuitem', { name: `review/${name}` })
  expect(option.getAttribute('aria-description')).toBe(`review/${name}`)
  fireEvent.keyDown(option, { key: 'ArrowDown' })
  expect(document.activeElement).toBe(option)
  expect(view.baseElement.querySelector('[role="tooltip"]')?.textContent).toBe(`review/${name}`)
  fireEvent.click(option)
  expect(view.getByRole('button', { name: `${dictionary['file.revised']} review/${name}` })).toBeTruthy()
  fireEvent.click(view.getByRole('button', { name: dictionary['file.compare'] }))
  await waitFor(() => { expect(view.getByText(dictionary['file.compareIdentical'])).toBeTruthy() })
  expect(compareFiles).toHaveBeenCalledWith(original, revised, false, expect.any(AbortSignal))
  const summary = view.getByRole('group', { name: `draft/${name} → review/${name}` })
  expect(summary.tabIndex).toBe(0)
  fireEvent.keyDown(document.body, { key: 'Tab' })
  act(() => { summary.focus() })
  expect(view.baseElement.querySelector('[role="tooltip"]')?.textContent).toBe(`draft/${name} → review/${name}`)
  expect(view.container.textContent).not.toContain('patent/')
  expect(view.container.innerHTML).not.toMatch(/\/folder\/|�/u)
})
