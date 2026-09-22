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
  { name: 'workflow', description: 'Run workflow', enabled: false, group: 'workflow' as const },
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
  it('places independent, disabled-by-default delegation switches before Goal and Market', async () => {
    const value = props()
    render(<ExtensionControl {...value} />)
    fireEvent.click(screen.getByRole('button', { name: 'Extensions' }))
    expect(screen.getAllByRole('menuitem').map(item => item.textContent)).toEqual(['Subagents', 'Workflows', 'Goal', 'Market'])
    await waitFor(() => { expect(value.listTools).toHaveBeenCalledOnce() })
    expect(screen.getByRole('menuitem', { name: 'Subagents' }).getAttribute('aria-pressed')).toBe('false')
    expect(screen.getByRole('menuitem', { name: 'Workflows' }).getAttribute('aria-pressed')).toBe('false')
  })

  it('toggles subagents without enabling workflows and preserves ordinary tools', async () => {
    const value = props()
    render(<ExtensionControl {...value} />)
    fireEvent.click(screen.getByRole('button', { name: 'Extensions' }))
    const subagents = screen.getByRole('menuitem', { name: 'Subagents' }) as HTMLButtonElement
    await waitFor(() => { expect(subagents.disabled).toBe(false) })
    fireEvent.click(subagents)
    await waitFor(() => { expect(subagents.getAttribute('aria-pressed')).toBe('true'); expect(subagents.disabled).toBe(false) })
    expect(value.selectTools).toHaveBeenLastCalledWith(['read', 'subagent', 'subagent_fork'], true)
    expect(screen.getByRole('menuitem', { name: 'Workflows' }).getAttribute('aria-pressed')).toBe('false')
    fireEvent.click(subagents)
    await waitFor(() => { expect(subagents.getAttribute('aria-pressed')).toBe('false'); expect(subagents.disabled).toBe(false) })
    expect(value.selectTools).toHaveBeenLastCalledWith(['read'], false)
  })

  it('preserves workflow consent when subagents are switched off', async () => {
    const value = props()
    render(<ExtensionControl {...value} />)
    fireEvent.click(screen.getByRole('button', { name: 'Extensions' }))
    const subagents = screen.getByRole('menuitem', { name: 'Subagents' }) as HTMLButtonElement
    const workflows = screen.getByRole('menuitem', { name: 'Workflows' }) as HTMLButtonElement
    await waitFor(() => { expect(subagents.disabled).toBe(false) })
    fireEvent.click(subagents)
    await waitFor(() => { expect(subagents.getAttribute('aria-pressed')).toBe('true'); expect(subagents.disabled).toBe(false) })
    fireEvent.click(workflows)
    await waitFor(() => { expect(workflows.getAttribute('aria-pressed')).toBe('true'); expect(workflows.disabled).toBe(false) })
    fireEvent.click(subagents)
    await waitFor(() => { expect(subagents.getAttribute('aria-pressed')).toBe('false'); expect(subagents.disabled).toBe(false) })
    expect(workflows.getAttribute('aria-pressed')).toBe('true')
    expect(value.selectTools).toHaveBeenLastCalledWith(['read', 'workflow'], true)
    fireEvent.click(workflows)
    await waitFor(() => { expect(workflows.getAttribute('aria-pressed')).toBe('false'); expect(workflows.disabled).toBe(false) })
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

  it('keeps Chat focused on search without a Market entry', async () => {
    const value = props('minimal')
    render(<ExtensionControl {...value} />)
    expect(value.listTools).not.toHaveBeenCalled()
    fireEvent.click(screen.getByRole('button', { name: 'Extensions' }))
    expect(screen.getAllByRole('menuitem').map(item => item.textContent)).toEqual(['Search'])
    expect(value.openMarket).not.toHaveBeenCalled()
    await waitFor(() => { expect(value.listTools).toHaveBeenCalledOnce() })
  })

  it('opens Market from Work', async () => {
    const value = props()
    render(<ExtensionControl {...value} />)
    fireEvent.click(screen.getByRole('button', { name: 'Extensions' }))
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
    await waitFor(() => { expect(search.getAttribute('aria-pressed')).toBe('true'); expect(search.disabled).toBe(false) })
    expect(value.selectTools).toHaveBeenCalledWith(['read', 'web_search'])
    fireEvent.click(search)
    await waitFor(() => { expect(search.getAttribute('aria-pressed')).toBe('false'); expect(search.disabled).toBe(false) })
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

  it('shows a choice immediately and restores it when the host rejects the save', async () => {
    const value = props()
    let reject!: (reason: Error) => void
    value.selectTools = vi.fn(() => new Promise<readonly string[]>((_resolve, fail) => { reject = fail }))
    render(<ExtensionControl {...value} />)
    fireEvent.click(screen.getByRole('button', { name: 'Extensions' }))
    const subagents = screen.getByRole('menuitem', { name: 'Subagents' }) as HTMLButtonElement
    await waitFor(() => { expect(subagents.disabled).toBe(false) })
    fireEvent.click(subagents)
    expect(subagents.getAttribute('aria-pressed')).toBe('true')
    expect(subagents.disabled).toBe(true)
    reject(new Error('Could not save this choice'))
    await waitFor(() => { expect(subagents.disabled).toBe(false) })
    expect(subagents.getAttribute('aria-pressed')).toBe('false')
    expect(screen.getByText('Could not save this choice')).toBeTruthy()
  })

  it('discards a completed save after the conversation mode has changed', async () => {
    const value = props()
    let resolve!: (names: readonly string[]) => void
    value.selectTools = vi.fn(() => new Promise<readonly string[]>(done => { resolve = done }))
    const view = render(<ExtensionControl {...value} />)
    fireEvent.click(screen.getByRole('button', { name: 'Extensions' }))
    const subagents = screen.getByRole('menuitem', { name: 'Subagents' }) as HTMLButtonElement
    await waitFor(() => { expect(subagents.disabled).toBe(false) })
    fireEvent.click(subagents)
    view.rerender(<ExtensionControl {...props('minimal')} />)
    resolve(['read', 'subagent'])
    fireEvent.click(screen.getByRole('button', { name: 'Extensions' }))
    const search = screen.getByRole('menuitem', { name: 'Search' }) as HTMLButtonElement
    await waitFor(() => { expect(search.disabled).toBe(false) })
    expect(search.getAttribute('aria-pressed')).toBe('false')
    expect(screen.queryByRole('menuitem', { name: 'Subagents' })).toBeNull()
  })
})
