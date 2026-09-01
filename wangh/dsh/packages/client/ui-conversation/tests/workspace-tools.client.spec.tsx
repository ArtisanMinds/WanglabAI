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
  vi.restoreAllMocks()
  delete (globalThis as { __DSH_EMBEDDED__?: unknown }).__DSH_EMBEDDED__
  window.history.replaceState({}, '', '/')
})

function pickerProps(
  binding: WorkspaceBindingState,
  bindWorkspace = vi.fn(async () => binding),
) {
  ;(globalThis as { __DSH_EMBEDDED__?: unknown }).__DSH_EMBEDDED__ = true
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
    root: '/home/user/workspace/.wangh/chats/opaque-a',
    label: 'Personal area',
    locked: false,
    projects: [
      { id: 2, name: 'Delivery', description: 'Release project', folderId: 'folder-delivery' },
      { id: 3, name: 'Research', folderId: 'folder-research' },
    ],
    folders: [
      { id: 'folder-delivery', name: 'Delivery', parentId: null, projectId: 2 },
      { id: 'folder-api', name: 'API', parentId: 'folder-delivery', projectId: 2 },
      { id: 'folder-release', name: 'Release', parentId: 'folder-api', projectId: 2 },
      { id: 'folder-research', name: 'Research', parentId: null, projectId: 3 },
    ],
  })

  it('starts in the unmetered personal area and reuses an existing project', async () => {
    const setup = pickerProps(binding())
    render(<ProjectWorkspacePicker {...setup.props} />)

    expect(await screen.findByRole('dialog', { name: 'Choose workspace' })).toBeTruthy()
    expect(
      screen.getByText('Private directory for this conversation; does not use workspace storage'),
    ).toBeTruthy()
    expect(screen.getByText('Workspaces')).toBeTruthy()
    expect(screen.getByRole('button', { name: /No workspace/ }).querySelector('svg')).toBeTruthy()
    expect(screen.getByRole('button', { name: /Delivery/ }).querySelector('svg')).toBeTruthy()
    fireEvent.click(screen.getByRole('button', { name: /Delivery/ }))

    await waitFor(() => {
      expect(setup.bindWorkspace).toHaveBeenCalledWith({
        projectId: 2,
        folderId: 'folder-delivery',
      })
    })
    expect(setup.props.onClose).toHaveBeenCalledOnce()
    setup.anchor.remove()
  })

  it('selects a nested OpenWebUI Folder without navigating or creating a chat', async () => {
    const setup = pickerProps(binding())
    render(<ProjectWorkspacePicker {...setup.props} />)

    const release = await screen.findByRole('button', { name: 'Release' })
    fireEvent.click(release)

    await waitFor(() => {
      expect(setup.bindWorkspace).toHaveBeenCalledWith({
        projectId: 2,
        folderId: 'folder-release',
      })
    })
    expect(window.location.pathname).toBe('/')
    expect(setup.props.onClose).toHaveBeenCalledOnce()
    setup.anchor.remove()
  })

  it('marks only the selected nested space', async () => {
    const setup = pickerProps({
      ...binding(),
      projectId: 2,
      folderId: 'folder-api',
    })
    render(<ProjectWorkspacePicker {...setup.props} />)

    expect((await screen.findByRole('button', { name: /^Delivery/ })).getAttribute('aria-pressed'))
      .toBe('false')
    expect(screen.getByRole('button', { name: 'API' }).getAttribute('aria-pressed')).toBe('true')
    expect(screen.getByRole('button', { name: 'Release' }).getAttribute('aria-pressed'))
      .toBe('false')
    setup.anchor.remove()
  })

  it('creates and binds a named project from the same picker', async () => {
    const setup = pickerProps(binding())
    render(<ProjectWorkspacePicker {...setup.props} />)

    await screen.findByRole('dialog', { name: 'Choose workspace' })
    expect(screen.queryByRole('textbox', { name: 'Workspace name' })).toBeNull()
    fireEvent.click(screen.getByRole('button', { name: 'New workspace' }))
    fireEvent.change(screen.getByRole('textbox', { name: 'Workspace name' }), {
      target: { value: 'Launch' },
    })
    fireEvent.change(screen.getByRole('textbox', { name: 'Description (optional)' }), {
      target: { value: 'Q4 launch' },
    })
    fireEvent.click(screen.getByRole('button', { name: 'Create' }))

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
    fireEvent.click(screen.getByRole('button', { name: 'New workspace' }))
    fireEvent.change(screen.getByRole('textbox', { name: 'Workspace name' }), {
      target: { value: 'Candidate workspace 1787699999' },
    })
    view.unmount()
    render(<ProjectWorkspacePicker {...setup.props} />)

    fireEvent.click(await screen.findByRole('button', { name: 'New workspace' }))
    expect((await screen.findByRole<HTMLInputElement>('textbox', { name: 'Workspace name' })).value)
      .toBe('Candidate workspace 1787699999')
    fireEvent.click(screen.getByRole('button', { name: 'Create' }))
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

  it('closes on an outside pointerdown or Escape but not an inside pointerdown', async () => {
    const setup = pickerProps(binding())
    render(<ProjectWorkspacePicker {...setup.props} />)

    await screen.findByRole('dialog', { name: 'Choose workspace' })
    fireEvent.pointerDown(screen.getByRole('textbox', { name: 'Search workspaces' }))
    expect(setup.props.onClose).not.toHaveBeenCalled()

    fireEvent.pointerDown(document.body)
    expect(setup.props.onClose).toHaveBeenCalledOnce()
    vi.mocked(setup.props.onClose).mockClear()

    fireEvent.keyDown(document, { key: 'Escape' })
    expect(setup.props.onClose).toHaveBeenCalledOnce()
    setup.anchor.remove()
  })

  it('opens above the anchor and clamps horizontally at the viewport edge', async () => {
    vi.spyOn(window, 'innerWidth', 'get').mockReturnValue(800)
    vi.spyOn(window, 'innerHeight', 'get').mockReturnValue(600)
    vi.spyOn(HTMLElement.prototype, 'offsetWidth', 'get').mockReturnValue(320)
    vi.spyOn(HTMLElement.prototype, 'offsetHeight', 'get').mockReturnValue(400)
    const setup = pickerProps(binding())
    vi.spyOn(setup.anchor, 'getBoundingClientRect').mockReturnValue({
      bottom: 574,
      height: 24,
      left: 700,
      right: 760,
      top: 550,
      width: 60,
      x: 700,
      y: 550,
      toJSON: () => ({}),
    })

    render(<ProjectWorkspacePicker {...setup.props} />)

    const dialog = await screen.findByRole('dialog', { name: 'Choose workspace' })
    expect(dialog.style.top).toBe('144px')
    expect(dialog.style.left).toBe('468px')
    expect(dialog.style.maxHeight).toBe('460px')
    setup.anchor.remove()
  })

  it('always opens above the composer even when there is room below', async () => {
    vi.spyOn(window, 'innerWidth', 'get').mockReturnValue(800)
    vi.spyOn(window, 'innerHeight', 'get').mockReturnValue(600)
    vi.spyOn(HTMLElement.prototype, 'offsetWidth', 'get').mockReturnValue(320)
    vi.spyOn(HTMLElement.prototype, 'offsetHeight', 'get').mockReturnValue(100)
    const setup = pickerProps(binding())
    vi.spyOn(setup.anchor, 'getBoundingClientRect').mockReturnValue({
      bottom: 274,
      height: 24,
      left: 100,
      right: 160,
      top: 250,
      width: 60,
      x: 100,
      y: 250,
      toJSON: () => ({}),
    })

    render(<ProjectWorkspacePicker {...setup.props} />)

    const dialog = await screen.findByRole('dialog', { name: 'Choose workspace' })
    expect(dialog.style.top).toBe('144px')
    expect(dialog.style.maxHeight).toBe('232px')
    setup.anchor.remove()
  })

  it('opens below a top-edge anchor instead of collapsing to zero height', async () => {
    vi.spyOn(window, 'innerWidth', 'get').mockReturnValue(800)
    vi.spyOn(window, 'innerHeight', 'get').mockReturnValue(600)
    vi.spyOn(HTMLElement.prototype, 'offsetWidth', 'get').mockReturnValue(320)
    vi.spyOn(HTMLElement.prototype, 'offsetHeight', 'get').mockReturnValue(400)
    const setup = pickerProps(binding())
    vi.spyOn(setup.anchor, 'getBoundingClientRect').mockReturnValue({
      bottom: 44,
      height: 24,
      left: 100,
      right: 160,
      top: 20,
      width: 60,
      x: 100,
      y: 20,
      toJSON: () => ({}),
    })

    render(<ProjectWorkspacePicker {...setup.props} />)

    const dialog = await screen.findByRole('dialog', { name: 'Choose workspace' })
    expect(dialog.style.top).toBe('50px')
    expect(dialog.style.maxHeight).toBe('460px')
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
