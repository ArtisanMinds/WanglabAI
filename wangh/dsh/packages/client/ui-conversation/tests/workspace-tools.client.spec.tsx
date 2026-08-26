// @vitest-environment jsdom

import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { createSnapshotStore } from '@deepseek-ai/dsh-client-runtime/client'
import { bindSnapshotSelector, makeTranslate } from '@deepseek-ai/dsh-client-test-runtime'
import { en as commonEn } from '@deepseek-ai/dsh-client-locale/src/locales/en.ts'
import type { WorkspaceBindingState } from '../src/client/contract/slots.ts'
import { en } from '../src/client/locales.ts'
import { ProjectWorkspacePicker } from '../src/client/skeleton/ProjectWorkspacePicker.tsx'
import { WorkspaceUtility } from '../src/client/skeleton/WorkspaceUtility.tsx'

const t = makeTranslate(en, commonEn)

afterEach(() => {
  cleanup()
  window.history.replaceState({}, '', '/')
})

function pickerProps(
  binding: WorkspaceBindingState,
  bindWorkspace = vi.fn(async () => binding),
) {
  const source = createSnapshotStore<WorkspaceBindingState | null>(binding)
  const anchor = document.createElement('button')
  document.body.appendChild(anchor)
  return {
    anchor,
    bindWorkspace,
    props: {
      open: true,
      anchorRef: { current: anchor },
      onClose: vi.fn(),
      selectedId: undefined,
      useWorkspaceBinding: bindSnapshotSelector(source),
      bindWorkspace,
      draft: { query: '', name: '', description: '' },
      t,
    } as unknown as Parameters<typeof ProjectWorkspacePicker>[0],
  }
}

describe('project workspace picker', () => {
  const binding = (): WorkspaceBindingState => ({
    projectId: null,
    root: '/home/user/workspace/.wangh/general/user-a',
    label: 'Personal area',
    locked: false,
    projects: [
      { id: 2, name: 'Delivery', description: 'Release project' },
      { id: 3, name: 'Research' },
    ],
  })

  it('starts in the unmetered personal area and reuses an existing project', async () => {
    const setup = pickerProps(binding())
    render(<ProjectWorkspacePicker {...setup.props} />)

    expect(await screen.findByRole('dialog', { name: 'Choose workspace' })).toBeTruthy()
    expect(screen.getByText('General area; does not use project storage')).toBeTruthy()
    fireEvent.click(screen.getByRole('button', { name: /Delivery/ }))

    await waitFor(() => { expect(setup.bindWorkspace).toHaveBeenCalledWith(2) })
    expect(setup.props.onClose).toHaveBeenCalledOnce()
    setup.anchor.remove()
  })

  it('creates and binds a named project from the same picker', async () => {
    const setup = pickerProps(binding())
    render(<ProjectWorkspacePicker {...setup.props} />)

    await screen.findByRole('dialog', { name: 'Choose workspace' })
    fireEvent.change(screen.getByRole('textbox', { name: 'Workspace name' }), {
      target: { value: 'Launch' },
    })
    fireEvent.change(screen.getByRole('textbox', { name: 'Description (optional)' }), {
      target: { value: 'Q4 launch' },
    })
    fireEvent.click(screen.getByRole('button', { name: 'New workspace' }))

    await waitFor(() => {
      expect(setup.bindWorkspace).toHaveBeenCalledWith({
        create: { name: 'Launch', description: 'Q4 launch' },
      })
    })
    setup.anchor.remove()
  })

  it('keeps a project draft when the startup session remounts the picker', async () => {
    const setup = pickerProps(binding())
    const view = render(<ProjectWorkspacePicker {...setup.props} />)

    await screen.findByRole('dialog', { name: 'Choose workspace' })
    fireEvent.change(screen.getByRole('textbox', { name: 'Workspace name' }), {
      target: { value: 'Candidate workspace 1787699999' },
    })
    view.unmount()
    render(<ProjectWorkspacePicker {...setup.props} />)

    expect((await screen.findByRole<HTMLInputElement>('textbox', { name: 'Workspace name' })).value)
      .toBe('Candidate workspace 1787699999')
    fireEvent.click(screen.getByRole('button', { name: 'New workspace' }))
    await waitFor(() => {
      expect(setup.bindWorkspace).toHaveBeenCalledWith({
        create: { name: 'Candidate workspace 1787699999' },
      })
    })
    setup.anchor.remove()
  })

  it('prevents project changes after the first message', async () => {
    const setup = pickerProps({ ...binding(), locked: true })
    render(<ProjectWorkspacePicker {...setup.props} />)

    await screen.findByRole('dialog', { name: 'Choose workspace' })
    expect(screen.getByRole<HTMLButtonElement>('button', { name: /Delivery/ }).disabled).toBe(true)
    expect(screen.getByRole<HTMLButtonElement>('button', { name: 'New workspace' }).disabled).toBe(true)
    expect(screen.getByText('Fixed after the first message')).toBeTruthy()
    setup.anchor.remove()
  })
})

describe('workspace utility', () => {
  it('opens Files at right and Terminal below through direct actions', () => {
    const openWorkspace = vi.fn()
    const openTerminal = vi.fn()
    const props = { openWorkspace, openTerminal, t } as unknown as Parameters<typeof WorkspaceUtility>[0]
    render(<WorkspaceUtility {...props} />)

    fireEvent.click(screen.getByRole('button', { name: 'Files' }))
    expect(openWorkspace).toHaveBeenCalledOnce()

    fireEvent.click(screen.getByRole('button', { name: 'Open terminal' }))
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
