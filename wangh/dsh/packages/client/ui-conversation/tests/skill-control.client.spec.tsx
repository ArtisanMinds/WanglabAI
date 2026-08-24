// @vitest-environment jsdom
import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import type { ComponentProps } from 'react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import type { SkillEntry } from '@deepseek-ai/dsh-api-remotes/client'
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
    fireEvent.click(screen.getByRole('button', { name: 'Capabilities' }))
    await screen.findByRole('menuitem', { name: /slides/i })
    expect(listSkills).toHaveBeenCalledOnce()

    await act(async () => {
      fireEvent.click(screen.getByRole('menuitem', { name: /slides/i }))
    })
    await waitFor(() => {
      expect(selectSkills).toHaveBeenCalledWith(['pdf-reader', 'slides'])
    })
    expect(screen.getByRole('button', { name: 'Capabilities 2/2' })).toBeTruthy()
  })

  it('removes the control after the first turn starts', () => {
    const { container } = render(<SkillControl {...props({ session: { blank: false } })} />)
    expect(container.innerHTML).toBe('')
  })

  it('shows a catalog failure without inventing capabilities', async () => {
    render(<SkillControl {...props({ listSkills: () => Promise.reject(new Error('catalog unavailable')) })} />)
    fireEvent.click(screen.getByRole('button', { name: 'Capabilities' }))
    expect(await screen.findByText('catalog unavailable')).toBeTruthy()
  })
})
