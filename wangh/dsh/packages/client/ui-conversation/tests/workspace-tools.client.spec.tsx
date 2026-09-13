// @vitest-environment jsdom

import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { createSnapshotStore } from '@deepseek-ai/dsh-client-runtime/client'
import { bindSnapshotSelector, makeTranslate } from '@deepseek-ai/dsh-client-test-runtime'
import { en as commonEn } from '@deepseek-ai/dsh-client-locale/src/locales/en.ts'
import type { WorkspaceBindingState } from '../src/client/contract/slots.ts'
import { en } from '../src/client/locales.ts'
import { ProjectWorkspacePicker } from '../src/client/skeleton/ProjectWorkspacePicker.tsx'
import { embeddedUtilityPanel, WorkspaceUtility } from '../src/client/skeleton/WorkspaceUtility.tsx'

const t = makeTranslate(en, commonEn)

afterEach(() => {
  cleanup()
  vi.restoreAllMocks()
  delete (globalThis as { __DSH_EMBEDDED__?: unknown }).__DSH_EMBEDDED__
  window.history.replaceState({}, '', '/')
})

function pickerProps(binding: WorkspaceBindingState, bindWorkspace = vi.fn(async () => binding)) {
  ;(globalThis as { __DSH_EMBEDDED__?: unknown }).__DSH_EMBEDDED__ = true
  const source = createSnapshotStore<WorkspaceBindingState | null>(binding)
  const anchor = document.createElement('button')
  document.body.appendChild(anchor)
  return {
    anchor,
    source,
    bindWorkspace,
    props: {
      open: true,
      anchorRef: { current: anchor },
      onClose: vi.fn(),
      selectedId: undefined,
      useWorkspaceBinding: bindSnapshotSelector(source),
      bindWorkspace,
      createFolder: vi.fn(),
      draft: { query: '' },
      t,
    } as unknown as Parameters<typeof ProjectWorkspacePicker>[0],
  }
}

describe('conversation folder picker', () => {
  const binding = (): WorkspaceBindingState => ({
    projectId: null,
    root: '/home/user/workspace/.wangh/chats/opaque-a',
    label: 'Personal area',
    locked: false,
    folders: [
      { id: 'folder-delivery', name: 'Delivery', parentId: null, projectId: 2 },
      { id: 'folder-api', name: 'API', parentId: 'folder-delivery', projectId: 2 },
      { id: 'folder-release', name: 'Release', parentId: 'folder-api', projectId: 2 },
      { id: 'folder-research', name: 'Research', parentId: null, projectId: null },
    ],
  })

  it('starts without a folder and selects an existing native folder', async () => {
    const setup = pickerProps(binding())
    render(<ProjectWorkspacePicker {...setup.props} />)

    expect(await screen.findByRole('dialog', { name: 'Choose folder' })).toBeTruthy()
    expect(screen.getByRole('button', { name: 'New folder' }).querySelector('svg')).toBeTruthy()
    expect(screen.getByText('Folders')).toBeTruthy()
    expect(screen.getByRole('button', { name: /No folder/ }).querySelector('svg')).toBeTruthy()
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

    expect((await screen.findByRole('button', { name: /^Delivery/ })).getAttribute('aria-pressed')).toBe('false')
    expect(screen.getByRole('button', { name: 'API' }).getAttribute('aria-pressed')).toBe('true')
    expect(screen.getByRole('button', { name: 'Release' }).getAttribute('aria-pressed')).toBe('false')
    setup.anchor.remove()
  })

  it('filters existing folders while keeping the shared creation entry available', async () => {
    const setup = pickerProps(binding())
    render(<ProjectWorkspacePicker {...setup.props} />)

    await screen.findByRole('dialog', { name: 'Choose folder' })
    expect(screen.queryByRole('textbox', { name: 'Folder name' })).toBeNull()
    expect(screen.getByRole('button', { name: 'New folder' })).toBeTruthy()
    expect(screen.queryByRole('button', { name: 'Browse subdirectories' })).toBeNull()
    expect(screen.queryByRole('combobox', { name: 'Parent folder' })).toBeNull()
    fireEvent.change(screen.getByRole('textbox', { name: 'Search folders' }), {
      target: { value: 'research' },
    })
    expect(screen.getByRole('button', { name: 'Research' })).toBeTruthy()
    expect(screen.queryByRole('button', { name: 'Delivery' })).toBeNull()
    fireEvent.change(screen.getByRole('textbox', { name: 'Search folders' }), {
      target: { value: 'unknown' },
    })
    expect(screen.getByText('No folders')).toBeTruthy()
    expect(screen.getByRole<HTMLButtonElement>('button', { name: 'New folder' }).disabled).toBe(false)
    expect(setup.bindWorkspace).not.toHaveBeenCalled()
    setup.anchor.remove()
  })

  it('opens the shared host dialog from an empty folder list without creating a private directory', async () => {
    const setup = pickerProps({ ...binding(), folders: [] })
    render(<ProjectWorkspacePicker {...setup.props} />)

    expect(await screen.findByText('No folders')).toBeTruthy()
    fireEvent.click(screen.getByRole('button', { name: 'New folder' }))
    expect(setup.props.createFolder).toHaveBeenCalledOnce()
    expect(setup.props.onClose).toHaveBeenCalledOnce()
    expect(setup.bindWorkspace).not.toHaveBeenCalled()
    setup.anchor.remove()
  })

  it('keeps the search when the startup session remounts the picker', async () => {
    const setup = pickerProps(binding())
    const view = render(<ProjectWorkspacePicker {...setup.props} />)

    await screen.findByRole('dialog', { name: 'Choose folder' })
    fireEvent.change(screen.getByRole('textbox', { name: 'Search folders' }), {
      target: { value: 'Research' },
    })
    view.unmount()
    render(<ProjectWorkspacePicker {...setup.props} />)

    expect((await screen.findByRole<HTMLInputElement>('textbox', { name: 'Search folders' })).value).toBe('Research')
    fireEvent.click(screen.getByRole('button', { name: 'Research' }))
    await waitFor(() => {
      expect(setup.bindWorkspace).toHaveBeenCalledWith({
        folderId: 'folder-research', projectId: null,
      })
    })
    setup.anchor.remove()
  })

  it('follows folder creation, renaming, and deletion from the shared catalog', async () => {
    const setup = pickerProps({ ...binding(), folderId: 'folder-delivery' })
    render(<ProjectWorkspacePicker {...setup.props} />)
    await screen.findByRole('button', { name: 'Delivery' })
    act(() => {
      setup.source.set({ ...binding(), folderId: 'folder-delivery', folders: [
        { id: 'folder-delivery', name: 'Renamed', parentId: null, projectId: 2 },
        { id: 'folder-new', name: 'New project', parentId: null, projectId: null },
      ] })
    })
    expect(screen.queryByRole('button', { name: 'Delivery' })).toBeNull()
    expect(screen.getByRole('button', { name: 'Renamed' }).getAttribute('aria-pressed')).toBe('true')
    expect(screen.getByRole('button', { name: 'New project' })).toBeTruthy()
    expect(screen.queryByRole('button', { name: 'Research' })).toBeNull()
    fireEvent.click(screen.getByRole('button', { name: 'No folder' }))
    await waitFor(() => { expect(setup.bindWorkspace).toHaveBeenCalledWith({ projectId: null, folderId: null }) })
    expect(window.location.pathname).toBe('/')
    expect(setup.props.onClose).toHaveBeenCalledOnce()
    setup.anchor.remove()
  })

  it('prevents folder changes after the first message', async () => {
    const setup = pickerProps({ ...binding(), locked: true })
    render(<ProjectWorkspacePicker {...setup.props} />)

    await screen.findByRole('dialog', { name: 'Choose folder' })
    expect(screen.getByRole<HTMLButtonElement>('button', { name: /Delivery/ }).disabled).toBe(true)
    expect(screen.getByRole<HTMLButtonElement>('button', { name: 'No folder' }).disabled).toBe(true)
    expect(screen.getByRole<HTMLButtonElement>('button', { name: 'New folder' }).disabled).toBe(true)
    expect(screen.getByText('Fixed after the first message')).toBeTruthy()
    setup.anchor.remove()
  })

  it('closes on an outside pointerdown or Escape but not an inside pointerdown', async () => {
    const setup = pickerProps(binding())
    render(<ProjectWorkspacePicker {...setup.props} />)

    await screen.findByRole('dialog', { name: 'Choose folder' })
    fireEvent.pointerDown(screen.getByRole('textbox', { name: 'Search folders' }))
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

    const dialog = await screen.findByRole('dialog', { name: 'Choose folder' })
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

    const dialog = await screen.findByRole('dialog', { name: 'Choose folder' })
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

    const dialog = await screen.findByRole('dialog', { name: 'Choose folder' })
    expect(dialog.style.top).toBe('50px')
    expect(dialog.style.maxHeight).toBe('460px')
    setup.anchor.remove()
  })
})

describe('workspace utility', () => {
  const parent = {} as MessageEventSource

  it('accepts only same-origin panel requests from the embedding parent', () => {
    expect(
      embeddedUtilityPanel(
        {
          origin: 'https://wangh.test',
          source: parent,
          data: { type: 'wangh:dsh:open-panel', panel: 'workspace' },
        },
        parent,
        'https://wangh.test',
      ),
    ).toBe('workspace')
    expect(
      embeddedUtilityPanel(
        {
          origin: 'https://other.test',
          source: parent,
          data: { type: 'wangh:dsh:open-panel', panel: 'terminal' },
        },
        parent,
        'https://wangh.test',
      ),
    ).toBeNull()
    expect(
      embeddedUtilityPanel(
        {
          origin: 'https://wangh.test',
          source: {} as MessageEventSource,
          data: { type: 'wangh:dsh:open-panel', panel: 'terminal' },
        },
        parent,
        'https://wangh.test',
      ),
    ).toBeNull()
  })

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
