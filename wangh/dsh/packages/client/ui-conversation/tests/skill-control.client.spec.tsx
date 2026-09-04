// @vitest-environment jsdom
import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import type { ComponentProps } from 'react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import type { SkillEntry, ToolEntry } from '@deepseek-ai/dsh-api-remotes/client'
import { makeTranslate } from '@deepseek-ai/dsh-client-test-runtime'
import { en as commonEn } from '@deepseek-ai/dsh-client-locale/src/locales/en.ts'
import { zh as commonZh } from '@deepseek-ai/dsh-client-locale/src/locales/zh.ts'
import { en, zh } from '../src/client/locales.ts'
import { SkillControl } from '../src/client/skeleton/SkillControl.tsx'

const t = makeTranslate(en, commonEn)
const tZh = makeTranslate(zh, commonZh)
const CATALOG: readonly SkillEntry[] = [
  {
    name: 'pdf',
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
const TOOLS: readonly ToolEntry[] = [
  { name: 'bash', description: 'Persistent terminal', enabled: true },
  { name: 'read', description: 'Read files', enabled: true },
  { name: 'skill', description: 'Load selected Skills', enabled: true },
  { name: 'exit_plan_mode', description: 'Exit plan mode', enabled: true },
  { name: 'web_search', description: 'Search the Web', enabled: true },
  { name: 'web_fetch', description: 'Fetch a Web page', enabled: true },
  { name: 'write', description: 'Write a file', enabled: true },
  { name: 'edit', description: 'Edit a file', enabled: true },
]
const WORK_TOOLS: readonly ToolEntry[] = [
  { name: 'bash', description: 'Terminal', enabled: true },
  { name: 'web_search', description: 'Search the Web', enabled: true },
  { name: 'web_fetch', description: 'Fetch a Web page', enabled: true },
  { name: 'write', description: 'Write a file', enabled: true },
  { name: 'job_list', description: 'List jobs', enabled: true },
  { name: 'subagent', description: 'Delegate work', enabled: true },
  { name: 'ask_user_question', description: 'Ask the user', enabled: false },
  { name: 'mcp__research__sources', description: 'Collect research sources', enabled: false },
]

afterEach(() => {
  cleanup()
  delete (window as Window & { __DSH_SESSION_ID__?: unknown }).__DSH_SESSION_ID__
})

const sessions = (preset: string) => (selector: (state: unknown) => unknown) =>
  selector({
    byId: { 'skill-session': { agentPreset: preset } },
  })

function props(overrides: Record<string, unknown> = {}): ComponentProps<typeof SkillControl> {
  return {
    sessionId: 'skill-session',
    session: { blank: true },
    useSession: vi.fn(),
    useSessions: sessions('minimal'),
    useWorkspaces: vi.fn(),
    listSkills: vi.fn(() => Promise.resolve(CATALOG)),
    selectSkills: vi.fn((names: readonly string[]) => Promise.resolve(names)),
    listTools: vi.fn(() => Promise.resolve(TOOLS)),
    selectTools: vi.fn((names: readonly string[]) => Promise.resolve(names)),
    t,
    ...overrides,
  } as unknown as ComponentProps<typeof SkillControl>
}

describe('SkillControl', () => {
  it('waits for the embedded Hero session before loading extensions', async () => {
    Object.defineProperty(window, '__DSH_SESSION_ID__', {
      configurable: true,
      value: 'hero-session',
    })
    const listTools = vi.fn(() => Promise.resolve(TOOLS))
    const listSkills = vi.fn(() => Promise.resolve(CATALOG))
    const view = render(
      <SkillControl
        {...props({
          sessionId: undefined,
          useSessions: (selector: (state: unknown) => unknown) => selector({ byId: {} }),
          listSkills,
          listTools,
        })}
      />,
    )

    const trigger = screen.getByRole('button', { name: /(?:Extensions|拓展)/ })
    expect(trigger).toBeTruthy()
    fireEvent.click(trigger)
    expect(await screen.findByRole('menuitem', { name: 'Loading capabilities…' })).toBeTruthy()
    expect(listSkills).not.toHaveBeenCalled()
    expect(listTools).not.toHaveBeenCalled()

    view.rerender(
      <SkillControl
        {...props({
          sessionId: undefined,
          useSessions: (selector: (state: unknown) => unknown) =>
            selector({
              byId: { 'hero-session': { agentPreset: 'minimal' } },
            }),
          listSkills,
          listTools,
        })}
      />,
    )
    await screen.findByRole('menuitem', { name: /^Search$/i })
    expect(listSkills).toHaveBeenCalledOnce()
    expect(listTools).toHaveBeenCalledOnce()
  })

  it('keeps Chat optional extensions disabled when the host reports an empty selection', async () => {
    Object.defineProperty(window, '__DSH_SESSION_ID__', {
      configurable: true,
      value: 'hero-chat-session',
    })
    const disabledTools = TOOLS.map((tool) => ({ ...tool, enabled: false }))
    render(
      <SkillControl
        {...props({
          sessionId: undefined,
          useSessions: (selector: (state: unknown) => unknown) =>
            selector({
              byId: { 'hero-chat-session': { agentPreset: 'minimal' } },
            }),
          listSkills: () => Promise.resolve(CATALOG.map((skill) => ({ ...skill, enabled: false }))),
          listTools: () => Promise.resolve(disabledTools),
        })}
      />,
    )

    fireEvent.click(screen.getByRole('button', { name: /(?:Extensions|拓展)/ }))
    const search = await screen.findByRole('menuitem', { name: /^Search$/i })
    const fetch = screen.getByRole('menuitem', { name: /fetch/i })
    expect(search.getAttribute('aria-pressed')).toBe('false')
    expect(fetch.getAttribute('aria-pressed')).toBe('false')
    expect(screen.queryByRole('menuitem', { name: /pdf/i })).toBeNull()
  })

  it('keeps an opened catalog alive while the initial Chat preset resolves', async () => {
    const skills = Promise.withResolvers<readonly SkillEntry[]>()
    const tools = Promise.withResolvers<readonly ToolEntry[]>()
    const listSkills = vi.fn(() => skills.promise)
    const listTools = vi.fn(() => tools.promise)
    const unresolved = (selector: (state: unknown) => unknown) =>
      selector({
        byId: { 'skill-session': { agentPreset: undefined } },
      })
    const view = render(<SkillControl {...props({ listSkills, listTools, useSessions: unresolved })} />)

    fireEvent.click(screen.getByRole('button', { name: /(?:Extensions|拓展)/ }))
    expect(await screen.findByRole('menuitem', { name: 'Loading capabilities…' })).toBeTruthy()

    view.rerender(
      <SkillControl
        {...props({
          listSkills,
          listTools,
          useSessions: sessions('minimal'),
        })}
      />,
    )
    await act(async () => {
      skills.resolve(CATALOG.map((skill) => ({ ...skill, enabled: false })))
      tools.resolve(TOOLS.map((tool) => ({ ...tool, enabled: false })))
    })

    expect(await screen.findByRole('menuitem', { name: /^Search$/i })).toBeTruthy()
    expect(screen.getByRole('button', { name: /(?:Extensions|拓展)/ }).getAttribute('aria-expanded')).toBe('true')
    expect(listSkills).toHaveBeenCalledOnce()
    expect(listTools).toHaveBeenCalledOnce()
  })

  it('loads on first open and persists an installed Skill toggle', async () => {
    const listSkills = vi.fn(() => Promise.resolve(CATALOG))
    const selectSkills = vi.fn((names: readonly string[]) => Promise.resolve(names))
    render(
      <SkillControl
        {...props({
          listSkills,
          selectSkills,
          useSessions: sessions('standard'),
        })}
      />,
    )

    expect(listSkills).not.toHaveBeenCalled()
    expect(screen.getByRole('button', { name: /(?:Extensions|拓展)/ }).textContent).toBe('Extensions')
    fireEvent.click(screen.getByRole('button', { name: /(?:Extensions|拓展)/ }))
    await screen.findByRole('menuitem', { name: /presentations/i })
    expect(screen.queryByText('Work · Complete work environment')).toBeNull()
    expect(listSkills).toHaveBeenCalledOnce()

    const pdf = screen.getByRole('menuitem', { name: /pdf/i })
    const slides = screen.getByRole('menuitem', { name: /presentations/i })
    expect(pdf.getAttribute('aria-pressed')).toBe('true')
    expect(slides.getAttribute('aria-pressed')).toBe('false')
    fireEvent.focus(slides)
    expect(screen.getByRole('tooltip').textContent).toBe(
      'Read, create, or edit PPTX presentations in the current workspace when needed',
    )
    fireEvent.blur(slides)

    await act(async () => {
      fireEvent.click(screen.getByRole('menuitem', { name: /presentations/i }))
    })
    await waitFor(() => {
      expect(selectSkills).toHaveBeenCalledWith(['pdf', 'slides'])
    })
    expect(screen.getByRole('button', { name: /(?:Extensions|拓展)/ }).getAttribute('aria-expanded')).toBe('true')
    expect(screen.getByRole('menuitem', { name: /presentations/i }).getAttribute('aria-pressed')).toBe('true')
  })

  it('renders installed Skills with DSH icons and applies bulk selection', async () => {
    const selectSkills = vi.fn((names: readonly string[]) => Promise.resolve(names))
    render(<SkillControl {...props({ selectSkills, useSessions: sessions('standard') })} />)

    fireEvent.click(screen.getByRole('button', { name: /(?:Extensions|拓展)/ }))
    const skill = await screen.findByRole('menuitem', { name: /pdf/i })
    expect(skill.querySelector('svg')).toBeTruthy()

    fireEvent.click(screen.getByRole('menuitem', { name: 'Disable all' }))
    await waitFor(() => {
      expect(selectSkills).toHaveBeenLastCalledWith([])
    })

    fireEvent.click(screen.getByRole('button', { name: /(?:Extensions|拓展)/ }))
    fireEvent.click(screen.getByRole('menuitem', { name: 'Enable all' }))
    await waitFor(() => {
      expect(selectSkills).toHaveBeenLastCalledWith(['pdf', 'slides'])
    })
  })

  it('keeps the control available after the first turn starts', () => {
    render(<SkillControl {...props({ session: { blank: false } })} />)
    expect(screen.getByRole('button', { name: /(?:Extensions|拓展)/ })).toBeTruthy()
  })

  it('shows a Tool catalog failure without inventing capabilities', async () => {
    render(<SkillControl {...props({ listTools: () => Promise.reject(new Error('catalog unavailable')) })} />)
    fireEvent.click(screen.getByRole('button', { name: /(?:Extensions|拓展)/ }))
    expect(await screen.findByText('catalog unavailable')).toBeTruthy()
    expect(screen.queryByRole('menuitem', { name: /search/i })).toBeNull()
    expect(screen.queryByRole('menuitem', { name: /fetch/i })).toBeNull()
    expect(screen.queryByRole('menuitem', { name: /code/i })).toBeNull()
  })

  it('keeps installed Skills available when the native Tool catalog fails', async () => {
    render(
      <SkillControl
        {...props({
          listTools: () => Promise.reject(new Error('tool catalog unavailable')),
          useSessions: sessions('standard'),
        })}
      />,
    )
    fireEvent.click(screen.getByRole('button', { name: /(?:Extensions|拓展)/ }))

    expect(await screen.findByText('tool catalog unavailable')).toBeTruthy()
    expect(screen.getByRole('menuitem', { name: /pdf/i })).toBeTruthy()
    expect(screen.getByRole('menuitem', { name: /presentations/i })).toBeTruthy()
  })

  it('never exposes or disables hidden base capabilities through bulk selection', async () => {
    const selectTools = vi.fn((names: readonly string[]) => Promise.resolve(names))
    render(<SkillControl {...props({ selectTools })} />)
    fireEvent.click(screen.getByRole('button', { name: /(?:Extensions|拓展)/ }))
    await screen.findByRole('menuitem', { name: /^Search$/i })

    expect(screen.queryByRole('menuitem', { name: 'bash' })).toBeNull()
    expect(screen.queryByRole('menuitem', { name: 'read' })).toBeNull()
    expect(screen.queryByRole('menuitem', { name: 'skill' })).toBeNull()
    expect(screen.queryByRole('menuitem', { name: /plan mode/i })).toBeNull()
    fireEvent.click(screen.getByRole('menuitem', { name: 'Disable all' }))

    await waitFor(() => {
      expect(selectTools).toHaveBeenLastCalledWith(['bash', 'read', 'skill', 'exit_plan_mode'])
    })
  })

  it('discards a catalog result from the previous session', async () => {
    const previous = Promise.withResolvers<readonly SkillEntry[]>()
    let previousSignal: AbortSignal | undefined
    const view = render(
      <SkillControl
        {...props({
          sessionId: 'previous-session',
          useSessions: sessions('standard'),
          listSkills: (signal: AbortSignal) => {
            previousSignal = signal
            return previous.promise
          },
        })}
      />,
    )
    fireEvent.click(screen.getByRole('button', { name: /(?:Extensions|拓展)/ }))

    view.rerender(
      <SkillControl
        {...props({
          sessionId: 'next-session',
          useSessions: sessions('standard'),
          listSkills: () => Promise.resolve(NEXT_CATALOG),
        })}
      />,
    )
    expect(previousSignal?.aborted).toBe(true)
    fireEvent.click(screen.getByRole('button', { name: /(?:Extensions|拓展)/ }))
    expect(await screen.findByRole('menuitem', { name: /presentations/i })).toBeTruthy()

    await act(async () => {
      previous.resolve(CATALOG)
    })
    expect(screen.getByRole('button', { name: /(?:Extensions|拓展)/ })).toBeTruthy()
    expect(screen.queryByRole('menuitem', { name: /pdf/i })).toBeNull()
  })

  it('keeps Chat focused and exposes the full catalog in Work', async () => {
    const listSkills = vi.fn(() => Promise.resolve(CATALOG))
    const listTools = vi.fn(() => Promise.resolve(WORK_TOOLS))
    const view = render(
      <SkillControl
        {...props({
          listSkills,
          listTools,
          useSessions: sessions('minimal'),
        })}
      />,
    )

    fireEvent.click(screen.getByRole('button', { name: /(?:Extensions|拓展)/ }))
    expect(await screen.findByRole('menuitem', { name: /^Search$/i })).toBeTruthy()
    expect(screen.getByRole('menuitem', { name: /fetch/i })).toBeTruthy()
    expect(screen.queryByRole('menuitem', { name: /pdf/i })).toBeNull()
    expect(screen.queryByRole('menuitem', { name: /presentations/i })).toBeNull()
    expect(screen.queryByRole('menuitem', { name: 'ask_user_question' })).toBeNull()

    view.rerender(
      <SkillControl
        {...props({
          listSkills,
          listTools,
          useSessions: sessions('standard'),
        })}
      />,
    )
    expect(screen.getByRole('button', { name: /(?:Extensions|拓展)/ }).textContent).toBe('Extensions')
    fireEvent.click(screen.getByRole('button', { name: /(?:Extensions|拓展)/ }))
    expect(await screen.findByRole('menuitem', { name: /presentations/i })).toBeTruthy()
    expect(screen.queryByText('Work · Complete work environment')).toBeNull()
    expect(screen.getByRole('menuitem', { name: /pdf/i })).toBeTruthy()
    expect(await screen.findByRole('menuitem', { name: /^Search$/i })).toBeTruthy()
    expect(screen.getByRole('menuitem', { name: /fetch/i })).toBeTruthy()
    expect(screen.getByRole('menuitem', { name: /code/i })).toBeTruthy()
    expect(screen.getByRole('menuitem', { name: /background jobs/i })).toBeTruthy()
    expect(screen.getByRole('menuitem', { name: /subagents/i })).toBeTruthy()
    const askUser = screen.getByRole('menuitem', { name: 'Ask user' })
    expect(askUser.querySelector('svg')).toBeTruthy()
    fireEvent.focus(askUser)
    expect(screen.getByRole('tooltip').textContent).toBe(
      'Ask the user for missing information or a decision when needed',
    )
    fireEvent.blur(askUser)
    expect(screen.queryByRole('menuitem', { name: /workflows/i })).toBeNull()
    expect(screen.getByRole('menuitem', { name: /MCP · research · sources/i })).toBeTruthy()
    expect(listSkills).toHaveBeenCalledTimes(2)
    expect(listTools).toHaveBeenCalledTimes(2)
  })

  it('shows loading instead of an empty catalog when Work opens immediately after switching', async () => {
    const workSkills = Promise.withResolvers<readonly SkillEntry[]>()
    const workTools = Promise.withResolvers<readonly ToolEntry[]>()
    const listSkills = vi
      .fn()
      .mockResolvedValueOnce(CATALOG.map((skill) => ({ ...skill, enabled: false })))
      .mockReturnValueOnce(workSkills.promise)
    const listTools = vi
      .fn()
      .mockResolvedValueOnce(TOOLS.map((tool) => ({ ...tool, enabled: false })))
      .mockReturnValueOnce(workTools.promise)
    const view = render(
      <SkillControl
        {...props({
          listSkills,
          listTools,
          useSessions: sessions('minimal'),
        })}
      />,
    )

    fireEvent.click(screen.getByRole('button', { name: /(?:Extensions|拓展)/ }))
    await screen.findByRole('menuitem', { name: /^Search$/i })

    view.rerender(
      <SkillControl
        {...props({
          listSkills,
          listTools,
          useSessions: sessions('standard'),
        })}
      />,
    )
    fireEvent.click(screen.getByRole('button', { name: /(?:Extensions|拓展)/ }))

    expect(screen.getByRole('menuitem', { name: 'Loading capabilities…' })).toBeTruthy()
    expect(screen.queryByRole('menuitem', { name: 'No optional capabilities in this mode' })).toBeNull()

    await act(async () => {
      workSkills.resolve(CATALOG.map((skill) => ({ ...skill, enabled: false })))
      workTools.resolve(WORK_TOOLS.map((tool) => ({ ...tool, enabled: false })))
    })

    expect(await screen.findByRole('menuitem', { name: /presentations/i })).toBeTruthy()
    expect(screen.getByRole('menuitem', { name: /^Search$/i }).getAttribute('aria-pressed')).toBe('false')
    expect(screen.getByRole('menuitem', { name: /background jobs/i }).getAttribute('aria-pressed')).toBe('false')
    expect(screen.getByRole('menuitem', { name: /pdf/i }).getAttribute('aria-pressed')).toBe('false')
    expect(listSkills).toHaveBeenCalledTimes(2)
    expect(listTools).toHaveBeenCalledTimes(2)
  })

  it('shows only catalog capabilities and localizes known Skills through i18n', async () => {
    render(
      <SkillControl
        {...props({
          t: tZh,
          useSessions: sessions('standard'),
          listSkills: () => Promise.resolve([CATALOG[0]!]),
          listTools: () => Promise.resolve(TOOLS),
        })}
      />,
    )

    fireEvent.click(screen.getByRole('button', { name: /(?:Extensions|拓展)/ }))
    const pdf = await screen.findByRole('menuitem', { name: 'PDF 文档' })
    expect(screen.queryByRole('menuitem', { name: /演示文稿|slides/i })).toBeNull()
    expect(screen.queryByRole('menuitem', { name: 'mcp · research · sources' })).toBeNull()
    fireEvent.focus(pdf)
    expect(screen.getByRole('tooltip').textContent).toBe('按需读取、提取、OCR 或生成当前工作区中的 PDF')
  })

  it('uses a single Extensions label for user-defined modes', async () => {
    const listTools = vi.fn(() => Promise.resolve(WORK_TOOLS))
    render(
      <SkillControl
        {...props({
          useSessions: sessions('research-private'),
          listTools,
        })}
      />,
    )

    const trigger = screen.getByRole('button', { name: /(?:Extensions|拓展)/ })
    expect(trigger.textContent).toBe('Extensions')
    expect(trigger.textContent).not.toContain('research-private')
    fireEvent.click(trigger)
    expect(screen.queryByText('Custom · Custom capability set')).toBeNull()
    expect(await screen.findByRole('menuitem', { name: /^Search$/i })).toBeTruthy()
    expect(screen.getByRole('menuitem', { name: /code/i })).toBeTruthy()
    expect(screen.getByRole('menuitem', { name: /background jobs/i })).toBeTruthy()
    expect(screen.getByRole('menuitem', { name: /MCP · research · sources/i })).toBeTruthy()
    expect(listTools).toHaveBeenCalledOnce()
  })

  it('localizes Ask user without exposing its protocol name', async () => {
    render(
      <SkillControl
        {...props({
          t: tZh,
          useSessions: sessions('standard'),
          listSkills: () => Promise.resolve([]),
          listTools: () => Promise.resolve(WORK_TOOLS),
        })}
      />,
    )

    fireEvent.click(screen.getByRole('button', { name: '拓展' }))
    const askUser = await screen.findByRole('menuitem', { name: '询问用户' })
    expect(askUser.textContent).not.toContain('ask_user_question')
    fireEvent.focus(askUser)
    expect(screen.getByRole('tooltip').textContent).toBe('需要补充信息或确认选项时向用户提问')
  })

  it('discards a selection result from the previous session', async () => {
    const previous = Promise.withResolvers<readonly string[]>()
    const view = render(
      <SkillControl
        {...props({
          sessionId: 'previous-session',
          useSessions: sessions('standard'),
          selectSkills: () => previous.promise,
        })}
      />,
    )
    fireEvent.click(screen.getByRole('button', { name: /(?:Extensions|拓展)/ }))
    fireEvent.click(await screen.findByRole('menuitem', { name: /presentations/i }))

    view.rerender(
      <SkillControl
        {...props({
          sessionId: 'next-session',
          useSessions: sessions('standard'),
          listSkills: () => Promise.resolve(NEXT_CATALOG),
        })}
      />,
    )
    fireEvent.click(screen.getByRole('button', { name: /(?:Extensions|拓展)/ }))
    await screen.findByRole('menuitem', { name: /presentations/i })
    expect(screen.getByRole('button', { name: /(?:Extensions|拓展)/ })).toBeTruthy()

    await act(async () => {
      previous.resolve(['slides'])
    })
    expect(screen.getByRole('button', { name: /(?:Extensions|拓展)/ })).toBeTruthy()
  })

  it('aborts a pending catalog request on unmount', () => {
    const pending = Promise.withResolvers<readonly SkillEntry[]>()
    let signal: AbortSignal | undefined
    const view = render(
      <SkillControl
        {...props({
          useSessions: sessions('standard'),
          listSkills: (nextSignal: AbortSignal) => {
            signal = nextSignal
            return pending.promise
          },
        })}
      />,
    )
    fireEvent.click(screen.getByRole('button', { name: /(?:Extensions|拓展)/ }))

    view.unmount()
    expect(signal?.aborted).toBe(true)
  })
})
