// @vitest-environment jsdom
import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import type { ComponentProps } from 'react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import type { SkillEntry, ToolEntry } from '@deepseek-ai/dsh-api-remotes/client'
import { makeTranslate } from '@deepseek-ai/dsh-client-test-runtime'
import { en as commonEn } from '@deepseek-ai/dsh-client-locale/src/locales/en.ts'
import { en } from '../src/client/locales.ts'
import { SkillControl } from '../src/client/skeleton/SkillControl.tsx'

const t = makeTranslate(en, commonEn)
const CATALOG: readonly SkillEntry[] = [
  {
    name: 'pdf-reader',
    description: 'Read PDF documents',
    modelInvocable: true,
    userInvocable: true,
    enabled: true,
  },
  {
    name: 'slides',
    description: 'Create presentations',
    modelInvocable: true,
    userInvocable: true,
    enabled: false,
  },
]
const NEXT_CATALOG: readonly SkillEntry[] = [
  {
    name: 'slides',
    description: 'Create presentations',
    modelInvocable: true,
    userInvocable: true,
    enabled: false,
  },
]

afterEach(cleanup)

function props(overrides: Record<string, unknown> = {}): ComponentProps<typeof SkillControl> {
  return {
    sessionId: 'skill-session',
    session: { blank: true },
    useSession: vi.fn(),
    useSessions: vi.fn(),
    useWorkspaces: vi.fn(),
    listSkills: vi.fn(() => Promise.resolve(CATALOG)),
    selectSkills: vi.fn((names: readonly string[]) => Promise.resolve(names)),
    listTools: vi.fn(() => Promise.resolve([])),
    selectTools: vi.fn((names: readonly string[]) => Promise.resolve(names)),
    t,
    ...overrides,
  } as unknown as ComponentProps<typeof SkillControl>
}

describe('SkillControl', () => {
  it('loads only on open and persists an installed Skill toggle', async () => {
    const listSkills = vi.fn(() => Promise.resolve(CATALOG))
    const selectSkills = vi.fn((names: readonly string[]) => Promise.resolve(names))
    render(<SkillControl {...props({ listSkills, selectSkills })} />)

    expect(listSkills).not.toHaveBeenCalled()
    fireEvent.click(screen.getByRole('button', { name: 'Skill' }))
    await screen.findByRole('menuitem', { name: /slides/i })
    expect(listSkills).toHaveBeenCalledOnce()

    await act(async () => {
      fireEvent.click(screen.getByRole('menuitem', { name: /slides/i }))
    })
    await waitFor(() => {
      expect(selectSkills).toHaveBeenCalledWith(['pdf-reader', 'slides'])
    })
    expect(screen.getByRole('button', { name: 'Skill' })).toBeTruthy()
  })

  it('persists a native tool toggle through tool.select', async () => {
    const tools: readonly ToolEntry[] = [
      { name: 'web_search', description: 'Search the web', enabled: true },
      { name: 'bash', description: 'Run shell commands', enabled: false },
    ]
    const selectTools = vi.fn((names: readonly string[]) => Promise.resolve(names))
    render(<SkillControl {...props({
      listSkills: () => Promise.resolve([]),
      listTools: () => Promise.resolve(tools),
      selectTools,
    })} />)

    fireEvent.click(screen.getByRole('button', { name: 'Skill' }))
    fireEvent.click(await screen.findByRole('menuitem', { name: /bash/i }))
    await waitFor(() => { expect(selectTools).toHaveBeenCalledWith(['web_search', 'bash']) })
    expect(screen.getByRole('button', { name: 'Skill' })).toBeTruthy()
  })

  it('groups Skills and tools with DSH icons and applies bulk selection', async () => {
    const tools: readonly ToolEntry[] = [
      { name: 'web_search', description: 'Search the web', enabled: true },
      { name: 'bash', description: 'Run shell commands', enabled: false },
    ]
    const selectSkills = vi.fn((names: readonly string[]) => Promise.resolve(names))
    const selectTools = vi.fn((names: readonly string[]) => Promise.resolve(names))
    render(<SkillControl {...props({
      listTools: () => Promise.resolve(tools),
      selectSkills,
      selectTools,
    })} />)

    fireEvent.click(screen.getByRole('button', { name: 'Skill' }))
    const skill = await screen.findByRole('menuitem', { name: /pdf-reader/i })
    const tool = screen.getByRole('menuitem', { name: /web_search/i })
    expect(screen.getByText('Skills')).toBeTruthy()
    expect(screen.getByText('Tools')).toBeTruthy()
    expect(skill.querySelector('svg')).toBeTruthy()
    expect(tool.querySelector('svg')).toBeTruthy()

    fireEvent.click(screen.getByRole('menuitem', { name: 'Disable all' }))
    await waitFor(() => {
      expect(selectSkills).toHaveBeenLastCalledWith([])
      expect(selectTools).toHaveBeenLastCalledWith([])
    })

    fireEvent.click(screen.getByRole('menuitem', { name: 'Enable all' }))
    await waitFor(() => {
      expect(selectSkills).toHaveBeenLastCalledWith(['pdf-reader', 'slides'])
      expect(selectTools).toHaveBeenLastCalledWith(['web_search', 'bash'])
    })
  })

  it('keeps the control available after the first turn starts', () => {
    render(<SkillControl {...props({ session: { blank: false } })} />)
    expect(screen.getByRole('button', { name: 'Skill' })).toBeTruthy()
  })

  it('shows a catalog failure without inventing capabilities', async () => {
    render(<SkillControl {...props({ listSkills: () => Promise.reject(new Error('catalog unavailable')) })} />)
    fireEvent.click(screen.getByRole('button', { name: 'Skill' }))
    expect(await screen.findByText('catalog unavailable')).toBeTruthy()
  })

  it('discards a catalog result from the previous session', async () => {
    const previous = Promise.withResolvers<readonly SkillEntry[]>()
    let previousSignal: AbortSignal | undefined
    const view = render(<SkillControl {...props({
      sessionId: 'previous-session',
      listSkills: (signal: AbortSignal) => {
        previousSignal = signal
        return previous.promise
      },
    })} />)
    fireEvent.click(screen.getByRole('button', { name: 'Skill' }))

    view.rerender(<SkillControl {...props({
      sessionId: 'next-session',
      listSkills: () => Promise.resolve(NEXT_CATALOG),
    })} />)
    expect(previousSignal?.aborted).toBe(true)
    fireEvent.click(screen.getByRole('button', { name: 'Skill' }))
    expect(await screen.findByRole('menuitem', { name: /slides/i })).toBeTruthy()

    await act(async () => { previous.resolve(CATALOG) })
    expect(screen.getByRole('button', { name: 'Skill' })).toBeTruthy()
    expect(screen.queryByText('pdf-reader')).toBeNull()
  })

  it('discards a selection result from the previous session', async () => {
    const previous = Promise.withResolvers<readonly string[]>()
    const view = render(<SkillControl {...props({
      sessionId: 'previous-session',
      selectSkills: () => previous.promise,
    })} />)
    fireEvent.click(screen.getByRole('button', { name: 'Skill' }))
    fireEvent.click(await screen.findByRole('menuitem', { name: /slides/i }))

    view.rerender(<SkillControl {...props({
      sessionId: 'next-session',
      listSkills: () => Promise.resolve(NEXT_CATALOG),
    })} />)
    fireEvent.click(screen.getByRole('button', { name: 'Skill' }))
    await screen.findByRole('menuitem', { name: /slides/i })
    expect(screen.getByRole('button', { name: 'Skill' })).toBeTruthy()

    await act(async () => { previous.resolve(['slides']) })
    expect(screen.getByRole('button', { name: 'Skill' })).toBeTruthy()
  })

  it('aborts a pending catalog request on unmount', () => {
    const pending = Promise.withResolvers<readonly SkillEntry[]>()
    let signal: AbortSignal | undefined
    const view = render(<SkillControl {...props({
      listSkills: (nextSignal: AbortSignal) => {
        signal = nextSignal
        return pending.promise
      },
    })} />)
    fireEvent.click(screen.getByRole('button', { name: 'Skill' }))

    view.unmount()
    expect(signal?.aborted).toBe(true)
  })
})
