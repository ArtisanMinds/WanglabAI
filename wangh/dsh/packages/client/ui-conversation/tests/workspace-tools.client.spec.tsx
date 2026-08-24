// @vitest-environment jsdom

import { act, cleanup, fireEvent, render, screen } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { createSnapshotStore } from '@deepseek-ai/dsh-client-runtime/client'
import type { ConversationSnapshot } from '@deepseek-ai/dsh-client-runtime/client'
import { bindSnapshotSelector, makeTranslate } from '@deepseek-ai/dsh-client-test-runtime'
import { en as commonEn } from '@deepseek-ai/dsh-client-locale/src/locales/en.ts'
import type { WorkspaceBindingState } from '../src/client/contract/slots.ts'
import { en } from '../src/client/locales.ts'
import { WorkspaceScopeControl } from '../src/client/skeleton/WorkspaceScopeControl.tsx'
import { WorkspaceUtility } from '../src/client/skeleton/WorkspaceUtility.tsx'

const t = makeTranslate(en, commonEn)

afterEach(() => {
  cleanup()
  window.history.replaceState({}, '', '/')
})

describe('workspace scope control', () => {
  it('shows no workspace before the first message and names a selected workspace clearly', async () => {
    const source = createSnapshotStore<WorkspaceBindingState | null>({
      projectId: null,
      root: '/home/user/.wangh/chats/private-id',
      locked: false,
      projects: [{ id: 2, name: 'Delivery' }],
    })
    const bindWorkspace = vi.fn(async (projectId: number | null) => {
      const next: WorkspaceBindingState = {
        projectId,
        root: projectId === null ? '/home/user/.wangh/chats/private-id' : '/home/user/projects/delivery',
        locked: false,
        projects: [{ id: 2, name: 'Delivery' }],
      }
      source.set(next)
      return next
    })
    const props = {
      session: { blank: true } as ConversationSnapshot,
      useWorkspaceBinding: bindSnapshotSelector(source),
      bindWorkspace,
      t,
    } as unknown as Parameters<typeof WorkspaceScopeControl>[0]
    const view = render(<WorkspaceScopeControl {...props} />)

    const select = screen.getByRole('combobox', { name: 'Choose workspace' }) as HTMLSelectElement
    expect(select.selectedOptions[0]?.textContent).toBe('No workspace')
    expect(view.queryByText('/home/user/.wangh/chats/private-id')).toBeNull()

    fireEvent.change(select, { target: { value: '2' } })
    await act(async () => { await Promise.resolve() })

    expect(bindWorkspace).toHaveBeenCalledWith(2)
    expect(select.selectedOptions[0]?.textContent).toBe('Workspace · Delivery')

    fireEvent.change(select, { target: { value: '' } })
    await act(async () => { await Promise.resolve() })
    expect(bindWorkspace).toHaveBeenLastCalledWith(null)
    expect(select.selectedOptions[0]?.textContent).toBe('No workspace')

    view.rerender(
      <WorkspaceScopeControl
        {...props}
        session={{ blank: false } as ConversationSnapshot}
      />,
    )
    expect(screen.queryByRole('combobox', { name: 'Choose workspace' })).toBeNull()
  })
})

describe('workspace utility', () => {
  it('offers only working Files and Terminal actions', () => {
    const openWorkspace = vi.fn()
    const openTerminal = vi.fn()
    const props = { openWorkspace, openTerminal, t } as unknown as Parameters<typeof WorkspaceUtility>[0]
    render(<WorkspaceUtility {...props} />)

    fireEvent.click(screen.getByRole('button', { name: 'Open tools' }))
    expect(screen.getByRole('menuitem', { name: 'Files' })).toBeTruthy()
    expect(screen.getByRole('menuitem', { name: 'Terminal' })).toBeTruthy()
    expect(screen.queryByText('Review')).toBeNull()
    expect(screen.queryByText('Browser')).toBeNull()
    expect(screen.queryByText('Side chat')).toBeNull()

    fireEvent.click(screen.getByRole('menuitem', { name: 'Files' }))
    expect(openWorkspace).toHaveBeenCalledOnce()

    fireEvent.click(screen.getByRole('button', { name: 'Open tools' }))
    fireEvent.click(screen.getByRole('menuitem', { name: 'Terminal' }))
    expect(openTerminal).toHaveBeenCalledOnce()
  })

  it('opens a workspace surface URL once without reopening after an inject refresh', () => {
    window.history.replaceState({}, '', '/?surface=workspace')
    const firstOpen = vi.fn()
    const props = {
      openWorkspace: firstOpen,
      openTerminal: vi.fn(),
      t,
    } as unknown as Parameters<typeof WorkspaceUtility>[0]
    const view = render(<WorkspaceUtility {...props} />)
    expect(firstOpen).toHaveBeenCalledOnce()

    const refreshedOpen = vi.fn()
    view.rerender(<WorkspaceUtility {...props} openWorkspace={refreshedOpen} />)
    expect(refreshedOpen).not.toHaveBeenCalled()
  })
})
