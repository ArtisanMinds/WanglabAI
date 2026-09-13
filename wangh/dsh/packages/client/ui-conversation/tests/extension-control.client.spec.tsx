// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import type { ComponentProps } from 'react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { makeTranslate } from '@deepseek-ai/dsh-client-test-runtime'
import { en as commonEn } from '@deepseek-ai/dsh-client-locale/src/locales/en.ts'
import { en } from '../src/client/locales.ts'
import { ExtensionControl } from '../src/client/skeleton/ExtensionControl.tsx'

const t = makeTranslate(en, commonEn)
const TOOLS = [
  { name: 'read', description: 'Read files', enabled: true, required: true },
  { name: 'web_search', description: 'Search the web', enabled: false },
  { name: 'subagent', description: 'Delegate work', enabled: false, group: 'subagents' as const },
  { name: 'subagent_fork', description: 'Fork work', enabled: false, group: 'subagents' as const },
  { name: 'workflow', description: 'Run workflow', enabled: false, group: 'subagents' as const },
]

function props(preset = 'standard') {
  return {
    sessionId: 'draft',
    useSessions: (select: (value: unknown) => unknown) => select({ byId: { draft: { agentPreset: preset } } }),
    listTools: vi.fn(async () => TOOLS),
    selectTools: vi.fn(async (names: readonly string[]) => names),
    insertGoal: vi.fn(() => true),
    openMarket: vi.fn(),
    t,
  } as unknown as ComponentProps<typeof ExtensionControl>
}

afterEach(cleanup)

describe('Extensions', () => {
  it('places the disabled-by-default subagent switch before Goal and Market', async () => {
    const value = props()
    render(<ExtensionControl {...value} />)
    fireEvent.click(screen.getByRole('button', { name: 'Extensions' }))
    expect(screen.getAllByRole('menuitem').map(item => item.textContent)).toEqual(['Subagents', 'Goal', 'Market'])
    await waitFor(() => { expect(value.listTools).toHaveBeenCalledOnce() })
    expect(screen.getByRole('menuitem', { name: 'Subagents' }).getAttribute('aria-pressed')).toBe('false')
  })

  it('toggles every delegation route together and preserves ordinary tools', async () => {
    const value = props()
    render(<ExtensionControl {...value} />)
    fireEvent.click(screen.getByRole('button', { name: 'Extensions' }))
    const subagents = screen.getByRole('menuitem', { name: 'Subagents' }) as HTMLButtonElement
    await waitFor(() => { expect(subagents.disabled).toBe(false) })
    fireEvent.click(subagents)
    await waitFor(() => { expect(subagents.getAttribute('aria-pressed')).toBe('true') })
    expect(value.selectTools).toHaveBeenLastCalledWith(['read', 'subagent', 'subagent_fork', 'workflow'], true)
    fireEvent.click(subagents)
    await waitFor(() => { expect(subagents.getAttribute('aria-pressed')).toBe('false') })
    expect(value.selectTools).toHaveBeenLastCalledWith(['read'], false)
  })

  it('inserts the manual goal command and closes the menu', () => {
    const value = props()
    render(<ExtensionControl {...value} />)
    fireEvent.click(screen.getByRole('button', { name: 'Extensions' }))
    fireEvent.click(screen.getByRole('menuitem', { name: 'Goal' }))
    expect(value.insertGoal).toHaveBeenCalledOnce()
    expect(screen.queryByRole('menu')).toBeNull()
  })

  it('opens Market directly from Chat without offering goals or Skills', async () => {
    const value = props('minimal')
    render(<ExtensionControl {...value} />)
    expect(value.listTools).not.toHaveBeenCalled()
    fireEvent.click(screen.getByRole('button', { name: 'Extensions' }))
    expect(screen.getAllByRole('menuitem').map(item => item.textContent)).toEqual(['Search', 'Market'])
    fireEvent.click(screen.getByRole('menuitem', { name: 'Market' }))
    expect(value.openMarket).toHaveBeenCalledOnce()
    await waitFor(() => { expect(value.listTools).toHaveBeenCalledOnce() })
  })

  it('toggles Chat search inside Extensions while preserving required tools', async () => {
    const value = props('minimal')
    render(<ExtensionControl {...value} />)
    expect(screen.queryByRole('button', { name: 'Search' })).toBeNull()
    fireEvent.click(screen.getByRole('button', { name: 'Extensions' }))
    const search = screen.getByRole('menuitem', { name: 'Search' }) as HTMLButtonElement
    await waitFor(() => { expect(search.disabled).toBe(false) })
    expect(search.getAttribute('aria-pressed')).toBe('false')
    fireEvent.click(search)
    await waitFor(() => { expect(search.getAttribute('aria-pressed')).toBe('true') })
    expect(value.selectTools).toHaveBeenCalledWith(['read', 'web_search'])
    fireEvent.click(search)
    await waitFor(() => { expect(search.getAttribute('aria-pressed')).toBe('false') })
    expect(value.selectTools).toHaveBeenLastCalledWith(['read'])
    fireEvent.click(screen.getByRole('button', { name: 'Extensions' }))
    fireEvent.click(screen.getByRole('button', { name: 'Extensions' }))
    expect(value.listTools).toHaveBeenCalledOnce()
  })

  it('removes the Chat-only search toggle when the draft switches to Work', async () => {
    const view = render(<ExtensionControl {...props('minimal')} />)
    fireEvent.click(screen.getByRole('button', { name: 'Extensions' }))
    await waitFor(() => { expect((screen.getByRole('menuitem', { name: 'Search' }) as HTMLButtonElement).disabled).toBe(false) })
    view.rerender(<ExtensionControl {...props()} />)
    fireEvent.click(screen.getByRole('button', { name: 'Extensions' }))
    expect(screen.queryByRole('menuitem', { name: 'Search' })).toBeNull()
  })
})
