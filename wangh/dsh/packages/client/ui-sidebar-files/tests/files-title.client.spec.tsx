// @vitest-environment jsdom
/** The chip title: the folder sheet, then the type's label. */
import { afterEach, describe, expect, it, vi } from 'vitest'
import { cleanup, render } from '@testing-library/react'
import type { ComponentProps } from 'react'
import type { SessionId } from '@deepseek-ai/dsh-session/types'
import type { PaneId, TabId } from '@deepseek-ai/dsh-client-ui-dockkit/client'
import { IconFolderCloseRegular } from '@deepseek-ai/dsh-client-ui-primitives/client'
import { FilesTitle } from '../src/client/FilesTitle.tsx'

afterEach(cleanup)

const SESSION = 'title-session' as SessionId
const TAB = 'title-tab' as TabId
const PANE = 'title-pane' as PaneId

function props(title: string, ready = true, selected?: SessionId): ComponentProps<typeof FilesTitle> {
  return {
    useTabInfo: () => ({ sidebar: { ready }, panel: { id: PANE }, tab: { id: TAB, title, visible: false, signal: new AbortController().signal } }),
    sessionId: SESSION,
    useSessions: <S,>(select: (value: { byId: Record<string, { cwd: string }> }) => S) => select({ byId: { [SESSION]: { cwd: '/work/app' } } }),
    useWorkspaceLabels: <S,>(select: (value: { bySession: Record<string, { scope: string }> }) => S) => select({ bySession: { [SESSION]: { scope: 'folder' } } }),
    useOnScreen: <S,>(select: (value: SessionId | undefined) => S) => select(selected),
    prepare: vi.fn(),
  } as unknown as ComponentProps<typeof FilesTitle>
}

describe('FilesTitle', () => {
  it('draws the folder sheet before the title text, sized to the chip line', () => {
    const { container } = render(<FilesTitle {...props('文件', true, SESSION)} />)
    const svg = container.querySelector('svg')
    expect(svg?.getAttribute('width')).toBe('16')
    expect(svg?.getAttribute('aria-hidden')).toBe('true')
    expect(container.textContent).toBe('文件')
    const shared = render(<IconFolderCloseRegular size={16} />)
    expect(svg?.innerHTML).toBe(shared.container.querySelector('svg')?.innerHTML)
  })

  it('prepares the foreground root and cancels preparation when its title unmounts', () => {
    const input = props('Files', true, SESSION)
    const view = render(<FilesTitle {...input} />)
    expect(input.prepare).toHaveBeenCalledWith(PANE, '/work/app', expect.any(AbortSignal), expect.any(AbortSignal), 'folder')
    const preparation = vi.mocked(input.prepare).mock.calls[0]![3]
    expect(preparation.aborted).toBe(false)
    view.unmount()
    expect(preparation.aborted).toBe(true)
  })

  it.each([
    [false, SESSION], [true, undefined], [true, 'background-session' as SessionId],
  ])('does not prepare pending or background titles (ready: %s, selected: %s)', (ready, selected) => {
    const input = props('Files', ready, selected)
    render(<FilesTitle {...input} />)
    expect(input.prepare).not.toHaveBeenCalled()
  })
})
