// @vitest-environment jsdom
import type { ComponentProps } from 'react'
import { afterEach, expect, it, vi } from 'vitest'
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { makeTranslate } from '@deepseek-ai/dsh-client-test-runtime'
import { zh as commonZh } from '@deepseek-ai/dsh-client-locale/src/locales/zh.ts'
import { EmbeddedWorkspaceSeat } from '../src/client/skeleton/EmbeddedWorkspaceSeat.tsx'
import { en, zh } from '../src/client/locales.ts'

afterEach(() => { cleanup() })

type Props = ComponentProps<typeof EmbeddedWorkspaceSeat>
const folders = [
  { id: 'robot', name: 'industrial_robot', label: '  ' },
  { id: 'patent', name: 'patent' },
]

function mount(folderId: string | null = null, t = makeTranslate(en)) {
  const state = { binding: { chatId: 'draft', sessionId: 's', root: '/r', chatPath: '/', folderId, locked: false, folders }, pending: false }
  // Only the folder-picker injection is under test; the remaining slot props are unused here.
  const props: Pick<Props, 'useFolderBinding' | 'selectFolder' | 'listSubdirectories' | 'selectSubdirectory' | 'createFolder' | 't'> = {
    useFolderBinding: selector => selector(state),
    selectFolder: vi.fn(async () => {}),
    listSubdirectories: vi.fn(async () => [{ parentId: 'robot', name: '两页PPT设计' }]),
    selectSubdirectory: vi.fn(async () => {}),
    createFolder: vi.fn(),
    t,
  }
  render(<EmbeddedWorkspaceSeat {...props as Props} />)
  fireEvent.click(screen.getByRole('button', { name: t('hero.chooseWorkspace') }))
  return props
}

it.each([[null, '默认工作区'], ['robot', 'industrial_robot']] as const)('labels the input selector for %s', (id, expected) => {
  const t = makeTranslate(zh, commonZh)
  mount(id, t)
  expect(screen.getByRole('button', { name: t('hero.chooseWorkspace') }).textContent).toBe(expected)
})

it('searches folders and their subdirectories and pins the folder actions below the list', async () => {
  const props = mount('robot')
  await waitFor(() => { expect(screen.getByRole('menuitem', { name: 'Open industrial_robot' })).toBeTruthy() })
  expect(screen.queryByRole('menuitem', { name: '两页PPT设计' })).toBeNull()
  expect(screen.getByRole('menuitem', { name: en['workspace.createFolder'] })).toBeTruthy()
  expect(screen.getByRole('menuitem', { name: en['workspace.workWithoutFolder'] })).toBeTruthy()
  fireEvent.change(screen.getByRole('searchbox', { name: en['workspace.searchFolders'] }), { target: { value: 'PPT' } })
  expect(screen.queryByRole('menuitem', { name: 'patent' })).toBeNull()
  fireEvent.click(screen.getByRole('menuitem', { name: 'industrial_robot / 两页PPT设计' }))
  expect(props.selectSubdirectory).toHaveBeenCalledWith({ parentId: 'robot', name: '两页PPT设计' })
})

it('offers no "don\'t use a folder" row while the conversation already has none', async () => {
  const props = mount(null)
  await waitFor(() => { expect(screen.getByRole('menuitem', { name: 'patent' })).toBeTruthy() })
  expect(screen.queryByRole('menuitem', { name: en['workspace.workWithoutFolder'] })).toBeNull()
  fireEvent.change(screen.getByRole('searchbox'), { target: { value: 'zzz' } })
  expect(screen.getByText(en['workspace.noFolderMatches'])).toBeTruthy()
  fireEvent.click(screen.getByRole('menuitem', { name: en['workspace.createFolder'] }))
  expect(props.createFolder).toHaveBeenCalledOnce()
})

 it('opens children with the arrow and returns to the root without selecting a folder', async () => {
  const props = mount()
  await waitFor(() => expect(screen.getByRole('menuitem', { name: 'Open industrial_robot' })).toBeTruthy())
  const list = screen.getByRole('menuitem', { name: 'patent' }).closest('[role=presentation]')!
  list.scrollTop = 80
  fireEvent.click(screen.getByRole('menuitem', { name: 'Open industrial_robot' }))
  expect(document.activeElement).toBe(screen.getByRole('searchbox'))
  expect(screen.getByRole('menuitem', { name: '两页PPT设计' })).toBeTruthy()
  expect(screen.queryByRole('menuitem', { name: 'patent' })).toBeNull()
  expect(props.selectFolder).not.toHaveBeenCalled()
  fireEvent.click(screen.getByRole('menuitem', { name: 'Back' }))
  expect(screen.getByRole('menuitem', { name: 'patent' }).closest('[role=presentation]')!.scrollTop).toBe(80)
  expect(document.activeElement).toBe(screen.getByRole('searchbox'))
 })
