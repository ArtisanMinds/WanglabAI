// @vitest-environment jsdom
import { cleanup, fireEvent, render } from '@testing-library/react'
import { afterEach, expect, it, vi } from 'vitest'
import { makeTranslate } from '@deepseek-ai/dsh-client-test-runtime'
import { FileChangesMenu } from '../src/client/FileChangesMenu.tsx'
import { en, zh } from '../src/client/locales.ts'
import type { WorkspaceEdit } from '@deepseek-ai/dsh-client-ui-primitives'
import type { FilesTabState } from '../src/client/store.ts'

const state: FilesTabState = { root: '/work', levels: {}, expanded: [], scrollTop: 0, autoRefresh: true }

afterEach(cleanup)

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
    compareFiles={vi.fn()} files={[]} openFile={openFile} back={back} t={makeTranslate(dictionary)} />)
  expect(view.queryByRole('dialog')).toBeNull()
  expect(view.getByText('colour = "red"')).toBeTruthy()
  expect(view.getByText('colour = "tan"')).toBeTruthy()
  expect(view.getByText(dictionary['file.diffUnavailable'])).toBeTruthy()
  expect(view.getByText(dictionary['file.diffTooLarge'])).toBeTruthy()
  expect(view.getByText(dictionary['file.diffComparisonLimit'])).toBeTruthy()
  expect(view.getByText(dictionary['file.modelEdit'])).toBeTruthy()
  fireEvent.click(view.getAllByRole('button', { name: dictionary['file.openChanged'] })[1]!)
  expect(openFile).toHaveBeenCalledWith('/work/draw_cat.py')
  fireEvent.click(view.getByRole('button', { name: dictionary['file.backToFiles'] }))
  expect(back).toHaveBeenCalledOnce()
})

it('groups absolute and relative targets, keeps filename tails visible, and reuses shared directory titles without rewriting open paths', () => {
  const path = '/work/.folder-files/.conversation-files/hash-id/report_with_a_long_distinctive_filename.md'
  const changes: WorkspaceEdit[] = [
    { id: 'absolute', time: 2, path, diffs: [{ path, oldText: 'before', newText: 'after' }] },
    { id: 'relative', time: 1, path: '.folder-files/.conversation-files/hash-id/./report_with_a_long_distinctive_filename.md' },
  ]
  const shared: FilesTabState = { ...state, levels: { '/work': { kind: 'ready', level: { truncated: false,
    entries: [{ name: 'Previous conversation', path: '.folder-files/.conversation-files/hash-id',
      absolute_path: '/store/.folder/uuid', type: 'directory', shared: true }] } } } }
  const openFile = vi.fn()
  const view = render(<FileChangesMenu useFileChanges={select => select(changes)} state={shared}
    compareFiles={vi.fn()} files={[]} openFile={openFile} back={vi.fn()} t={makeTranslate(en)} />)
  expect(view.getAllByRole('button', { pressed: true })).toHaveLength(1)
  expect(view.container.textContent).toContain('report_with_a_long_distinctive_filename.md')
  expect(view.container.textContent).toContain('Previous conversation')
  expect(view.container.textContent).not.toContain('hash-id')
  expect(view.container.textContent).not.toContain('/work')
  fireEvent.click(view.getAllByRole('button', { name: en['file.openChanged'] })[0]!)
  expect(openFile).toHaveBeenCalledWith(path)
  expect(changes[0]?.diffs?.[0]?.path).toBe(path)
  fireEvent.click(view.getByRole('tab', { name: en['file.compare'] }))
  expect(view.getByLabelText(en['file.original']).getAttribute('value')).toBe(path)
  expect(view.getByLabelText(en['file.revised'])).toBeTruthy()
})

it('keeps equal filenames in distinct labeled directories separate and conceals unloaded legacy storage identities', () => {
  const changes: WorkspaceEdit[] = [
    { id: 'a', time: 3, path: '/work/a/report.md' },
    { id: 'b', time: 2, path: '/work/b/report.md' },
    { id: 'legacy', time: 1, path: '/work/.folders/00000000-1111-4222-8333-444444444444/摘要_修订稿.md' },
  ]
  const labeled: FilesTabState = { ...state, levels: { '/work': { kind: 'ready', level: { truncated: false, entries: [
    { name: 'First conversation', type: 'directory', path: 'a' },
    { name: 'Second conversation', type: 'directory', path: 'b' },
  ] } } } }
  const view = render(<FileChangesMenu useFileChanges={select => select(changes)} state={labeled}
    compareFiles={vi.fn()} files={[]} openFile={vi.fn()} back={vi.fn()} t={makeTranslate(en)} />)
  expect(view.getByRole('button', { name: 'First conversation/report.md' })).toBeTruthy()
  expect(view.getByRole('button', { name: 'Second conversation/report.md' })).toBeTruthy()
  expect(view.getByRole('button', { name: 'Shared files/摘要_修订稿.md' })).toBeTruthy()
  expect(view.container.innerHTML).not.toContain('00000000-1111-4222-8333-444444444444')
  expect(view.container.textContent).not.toContain('.folders')
})

it('keeps comparisons cancelable and aborts an active comparison when returning to files', () => {
  const signals: AbortSignal[] = []
  const changes: WorkspaceEdit[] = [{ id: 'file', time: 1, path: 'original.md' }]
  const compareFiles = vi.fn((_original: string, _revised: string, _whitespace: boolean, signal: AbortSignal) => {
    signals.push(signal)
    return new Promise<never>(() => {})
  })
  const view = render(<FileChangesMenu useFileChanges={select => select(changes)} state={state}
    compareFiles={compareFiles} files={['original.md', 'revised.md']} openFile={vi.fn()}
    back={() => { view.unmount() }} t={makeTranslate(en)} />)
  fireEvent.click(view.getByRole('tab', { name: en['file.compare'] }))
  fireEvent.change(view.getByLabelText(en['file.revised']), { target: { value: 'revised.md' } })
  fireEvent.click(view.getByRole('button', { name: en['file.compare'] }))
  expect(compareFiles).toHaveBeenCalledWith('/work/original.md', 'revised.md', false, expect.any(AbortSignal))
  expect(fireEvent.click(view.getByRole('button', { name: en['file.cancel'] }))).toBe(false)
  expect(signals[0]?.aborted).toBe(true)
  expect(compareFiles).toHaveBeenCalledTimes(1)
  fireEvent.click(view.getByRole('button', { name: en['file.compare'] }))
  expect(compareFiles).toHaveBeenCalledTimes(2)
  fireEvent.click(view.getByRole('button', { name: en['file.backToFiles'] }))
  expect(signals[1]?.aborted).toBe(true)
})
