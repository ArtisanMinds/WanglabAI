// @vitest-environment jsdom
import type { ComponentProps } from 'react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import type { SessionListState } from '@deepseek-ai/dsh-api-session-controller/client'
import type { SessionToolChoice } from '@deepseek-ai/dsh-api-remotes/client'
import type { SessionId } from '@deepseek-ai/dsh-session/types'
import { makeTranslate, sessionSnapshot } from '@deepseek-ai/dsh-client-test-runtime'
import type { InputState } from '../src/client/contract/input.ts'
import { ExtensionControl } from '../src/client/skeleton/ExtensionControl.tsx'
import { en, zh } from '../src/client/locales.ts'

afterEach(() => { cleanup(); vi.unstubAllGlobals() })

type Props = ComponentProps<typeof ExtensionControl>
const sessionId = 'image-session' as SessionId

function mount(preset: 'minimal' | 'standard', locale: 'en' | 'zh' = 'en', enabled = false,
  team?: { enabled: boolean }, agentsEnabled = true) {
  let catalog: readonly SessionToolChoice[] = [
    { name: 'read', description: '', enabled: true, required: true },
    { name: 'web_search', description: '', enabled: true, required: preset === 'standard' },
    { name: 'web_fetch', description: '', enabled: true, required: preset === 'standard' },
        { name: 'web_research', description: '', enabled: false, required: false },
    { name: 'generate_image', description: '', enabled, required: false },
    ...(preset === 'standard' ? [
      { name: 'subagent', description: '', enabled: agentsEnabled, required: false, group: 'subagents' as const },
      ...team === undefined ? [] : [{ name: 'team_task_list', description: '', enabled: false, required: false, group: 'subagents' as const }],
    ] : []),
  ]
  const state: SessionListState = {
    ids: [sessionId], phase: 'ready', projectionsBySession: {},
    byId: { [sessionId]: { id: sessionId, displayTitle: 'Image session', running: false, retainedBy: {}, blank: true,
      updatedAt: 0, projectionValues: { agentPreset: preset } } },
  }
  const listTools = vi.fn(async () => catalog)
  const session = sessionSnapshot(sessionId)
  const input: InputState = { draft: '', attachmentIds: [], draftRev: 0, phase: 'plain', occurrences: [], queue: [] }
  const selectTools = vi.fn< Props['selectTools'] >(async names => {
    catalog = catalog.map(tool => ({ ...tool, enabled: names.includes(tool.name) }))
    return names
  })
  const enableProfessional = (): void => {
    catalog = catalog.map(tool => tool.name === 'web_research' ? { ...tool, enabled: true } : tool)
  }
  // Unused framework props are outside this menu's presentation fixture.
  const props = { sessionId, useSession: selector => selector(session), useInput: selector => selector(input),
    useProjection: (key, selector) => {
      const value = key === 'agentTeam' ? team : undefined
      return selector === undefined ? value : selector(value as never)
    },
    useSessions: selector => selector(state), listTools, selectTools,
    insertGoal: () => true, t: makeTranslate(locale === 'en' ? en : zh) } as Props
  const view = render(<ExtensionControl {...props} />)
  const open = async () => {
    fireEvent.click(screen.getByRole('button', { name: locale === 'en' ? 'Extensions' : '拓展' }))
    const item = await screen.findByRole<HTMLButtonElement>('menuitemcheckbox', { name: locale === 'en' ? 'Image generation' : '智能生图' })
    await waitFor(() => { expect(item.disabled).toBe(false) })
    return item
  }
  return { view, props, selectTools, listTools, open, enableProfessional }
}

describe('image generation extension', () => {
  it.each(['minimal', 'standard'] as const)('toggles in %s while preserving selected tools and delegation consent', async preset => {
    const fixture = mount(preset)
    fireEvent.click(await fixture.open())
    const selected = ['read', 'web_search', 'web_fetch', 'generate_image', ...(preset === 'standard' ? ['subagent'] : [])]
    await waitFor(() => { expect(fixture.selectTools).toHaveBeenCalledWith(selected) })
    const item = await screen.findByRole<HTMLButtonElement>('menuitemcheckbox', { name: 'Image generation' })
    await waitFor(() => { expect(item.disabled).toBe(false) })
    fireEvent.click(item)
    await waitFor(() => { expect(fixture.selectTools).toHaveBeenLastCalledWith(selected.filter(name => name !== 'generate_image')) })
  })

  it('restores a saved enabled selection in Chinese after remount', async () => {
    const fixture = mount('minimal', 'zh', true)
    fixture.view.unmount()
    render(<ExtensionControl {...fixture.props} />)
    fireEvent.click(await fixture.open())
    await waitFor(() => { expect(fixture.selectTools).toHaveBeenCalledWith(['read', 'web_search', 'web_fetch']) })
  })

  it('rolls back a rejected change so retry enables the tool', async () => {
    const fixture = mount('standard')
    fixture.selectTools.mockRejectedValueOnce(new Error('Save failed'))
    fireEvent.click(await fixture.open())
    await screen.findByRole('menuitem', { name: 'Save failed' })
    fireEvent.click(screen.getByRole<HTMLButtonElement>('menuitemcheckbox', { name: 'Image generation' }))
    await waitFor(() => { expect(fixture.selectTools).toHaveBeenCalledTimes(2) })
    expect(fixture.selectTools.mock.calls[1]).toEqual(fixture.selectTools.mock.calls[0])
  })

  it('exposes checked state and explains the whole image row to keyboard users', async () => {
    const fixture = mount('minimal')
    const item = await fixture.open()
    expect(item.getAttribute('aria-checked')).toBe('false')
    expect(item.getAttribute('aria-description')).toBe('Use an image model to generate or edit images')
    expect(item.querySelector('button')).toBeNull()
    const trigger = screen.getByRole('button', { name: 'Extensions' })
    trigger.focus()
    fireEvent.keyDown(trigger, { key: 'End' })
    expect(document.activeElement).toBe(item)
    expect(screen.getByRole('tooltip').textContent).toBe('Use an image model to generate or edit images')
    fireEvent.click(item)
    await waitFor(() => { expect(item.disabled).toBe(false) })
    expect(item.getAttribute('aria-checked')).toBe('true')
    expect(screen.getByRole('menu')).toBeTruthy()
    fireEvent.keyDown(item, { key: 'Tab' })
    expect(fixture.selectTools).toHaveBeenCalledOnce()
    expect(screen.queryByRole('menu')).toBeNull()
    expect(document.activeElement).toBe(trigger)
  })

  it('offers an immediate retry when the optional tool catalog fails to load', async () => {
    const fixture = mount('minimal')
    fixture.listTools.mockRejectedValueOnce(new Error('Catalog unavailable'))
    fireEvent.click(screen.getByRole('button', { name: 'Extensions' }))
    const retry = await screen.findByRole('menuitem', { name: 'Retry' })
    fireEvent.click(retry)
    const item = await screen.findByRole<HTMLButtonElement>('menuitemcheckbox', { name: 'Image generation' })
    await waitFor(() => { expect(item.disabled).toBe(false) })
    expect(fixture.listTools).toHaveBeenCalledTimes(2)
    expect(screen.queryByRole('menuitem', { name: 'Retry' })).toBeNull()
  })

  it.each(['running', 'queued', 'pending', 'adjudicating', 'submitting'] as const)('keeps the menu viewable but prevents tool changes while %s', async phase => {
    const fixture = mount('standard')
    await fixture.open()
    const props: Props = {
      ...fixture.props,
      useSession: selector => selector({ ...sessionSnapshot(sessionId), running: phase === 'running',
        pendingSubmissions: phase === 'pending' ? [{ requestId: 'pending' as never, placement: 'transcript',
          text: 'First prompt', time: 0, attachments: [] }] : [] }),
      useInput: selector => selector({ draft: '', attachmentIds: [], draftRev: 0, occurrences: [],
        queue: phase === 'queued' ? [{ id: 'queued' as never, role: 'user', source: { kind: 'user' },
          content: [{ type: 'text', text: 'Next prompt' }] }] : [],
        phase: phase === 'adjudicating' || phase === 'submitting' ? phase : 'plain' }),
    }
    fixture.view.rerender(<ExtensionControl {...props} />)
    const item = await screen.findByRole<HTMLButtonElement>('menuitemcheckbox', { name: 'Image generation' })
    expect(item.getAttribute('aria-disabled')).toBe('true')
    expect(item.getAttribute('aria-description')).toBe('Available after the current response finishes')
    fireEvent.click(item)
    expect(fixture.selectTools).not.toHaveBeenCalled()
    fixture.view.rerender(<ExtensionControl {...fixture.props} />)
    expect(item.disabled).toBe(false)
  })
})

describe('embedded subagents', () => {
  it('uses one existing switch for subagents and shared tasks', async () => {
    const fixture = mount('standard', 'en', false, { enabled: false }, false)
    const selectTeamMode = vi.fn(async () => {})
    fixture.view.rerender(<ExtensionControl {...fixture.props} selectTeamMode={selectTeamMode} />)
    await fixture.open()
    expect(screen.queryByRole('menuitemcheckbox', { name: 'Agent teamwork' })).toBeNull()
    const toggle = screen.getByRole('menuitemcheckbox', { name: 'Subagents' })
    expect(toggle.getAttribute('aria-haspopup')).toBeNull()
    fireEvent.click(toggle)
    await waitFor(() => { expect(fixture.selectTools).toHaveBeenCalledWith(['read', 'web_search', 'web_fetch', 'subagent', 'team_task_list'], true) })
    expect(selectTeamMode).toHaveBeenCalledExactlyOnceWith(true)
    expect(screen.queryByRole('dialog')).toBeNull()
  })

  it('turns off shared tasks with subagents and retains failures for retry', async () => {
    const fixture = mount('standard', 'en', false, { enabled: true })
    const selectTeamMode = vi.fn(async () => {})
    selectTeamMode.mockRejectedValueOnce(new Error('Save failed'))
    fixture.view.rerender(<ExtensionControl {...fixture.props} selectTeamMode={selectTeamMode} />)
    await fixture.open()
    fireEvent.click(screen.getByRole('menuitemcheckbox', { name: 'Subagents' }))
    await screen.findByRole('menuitem', { name: 'Save failed' })
    expect(fixture.selectTools).not.toHaveBeenCalled()
    const toggle = screen.getByRole('menuitemcheckbox', { name: 'Subagents' })
    expect(toggle.getAttribute('aria-checked')).toBe('true')
    fireEvent.click(toggle)
    await waitFor(() => { expect(fixture.selectTools).toHaveBeenCalledWith(['read', 'web_search', 'web_fetch'], false) })
    expect(selectTeamMode).toHaveBeenLastCalledWith(false)
  })

  it('keeps subagents out of Chat', async () => {
    const fixture = mount('minimal', 'en', false, { enabled: false })
    fixture.view.rerender(<ExtensionControl {...fixture.props} selectTeamMode={vi.fn(async () => {})} />)
    await fixture.open()
    expect(screen.queryByRole('menuitemcheckbox', { name: 'Subagents' })).toBeNull()
    expect(screen.queryByRole('menuitemcheckbox', { name: 'Agent teamwork' })).toBeNull()
  })
})

describe('combined Search extension', () => {
  it.each(['en', 'zh'] as const)('controls both web tools with one switch in %s and preserves the saved choice', async locale => {
    const fixture = mount('minimal', locale)
    await fixture.open()
    const label = locale === 'en' ? 'Search' : '联网搜索'
    const item = screen.getByRole<HTMLButtonElement>('menuitemcheckbox', { name: label })
    expect(screen.queryByRole('menuitemcheckbox', { name: locale === 'en' ? 'Fetch' : '抓取' })).toBeNull()
    expect(item.getAttribute('aria-checked')).toBe('true')
    fireEvent.click(item)
    await waitFor(() => { expect(fixture.selectTools).toHaveBeenCalledWith(['read'], undefined, { fetch: false }) })
    await waitFor(() => { expect(item.disabled).toBe(false) })
    expect(item.getAttribute('aria-checked')).toBe('false')
    fixture.view.unmount()
    render(<ExtensionControl {...fixture.props} />)
    await fixture.open()
    const restored = screen.getByRole<HTMLButtonElement>('menuitemcheckbox', { name: label })
    expect(restored.getAttribute('aria-checked')).toBe('false')
    fireEvent.click(restored)
    await waitFor(() => { expect(fixture.selectTools).toHaveBeenLastCalledWith(['read', 'web_search', 'web_fetch'], undefined, { fetch: true }) })
  })

  it('restores both tools after a rejected switch without losing unrelated choices', async () => {
    const fixture = mount('minimal', 'en', true)
    await fixture.open()
    fixture.selectTools.mockRejectedValueOnce(new Error('Save failed'))
    fireEvent.click(screen.getByRole<HTMLButtonElement>('menuitemcheckbox', { name: 'Search' }))
    await screen.findByRole('menuitem', { name: 'Save failed' })
    expect(screen.getByRole<HTMLButtonElement>('menuitemcheckbox', { name: 'Search' }).getAttribute('aria-checked')).toBe('true')
    expect(screen.getByRole<HTMLButtonElement>('menuitemcheckbox', { name: 'Image generation' }).getAttribute('aria-checked')).toBe('true')
  })

  it('omits web switches in Work and retains both required tools', async () => {
    const fixture = mount('standard')
    fireEvent.click(await fixture.open())
    expect(screen.queryByRole('menuitemcheckbox', { name: 'Search' })).toBeNull()
    expect(screen.queryByRole('menuitemcheckbox', { name: 'Fetch' })).toBeNull()
    await waitFor(() => { expect(fixture.selectTools).toHaveBeenCalledWith(['read', 'web_search', 'web_fetch', 'generate_image', 'subagent']) })
  })
})

describe('market extension', () => {
  it('opens Extensions and shows professional search enabled after market activation', async () => {
    const fixture = mount('minimal')
    fixture.enableProfessional()
    fireEvent(window, new MessageEvent('message', { origin: window.location.origin, source: window.parent,
      data: { type: 'wangh:dsh:open-extensions', sessionId } }))
    const menu = await screen.findByRole('menu')
    expect(menu).toBeTruthy()
    const item = await screen.findByRole<HTMLButtonElement>('menuitemcheckbox', { name: 'Professional search' })
    await waitFor(() => { expect(item.getAttribute('aria-checked')).toBe('true') })
    expect(fixture.listTools).toHaveBeenCalledOnce()
  })

  it.each(['minimal', 'standard'] as const)('uses the host navigation four-square glyph and opens the market in %s', (preset) => {
    const fixture = mount(preset)
    const openMarket = vi.fn()
    fixture.view.rerender(<ExtensionControl {...fixture.props} openMarket={openMarket} />)
    fireEvent.click(screen.getByRole('button', { name: 'Extensions' }))
    const market = screen.getByRole('menuitem', { name: 'Market' })
    const squares = [...market.querySelectorAll('svg rect')]
    expect(squares.map(square => [square.getAttribute('x'), square.getAttribute('y')])).toEqual([
      ['3', '3'], ['14', '3'], ['3', '14'], ['14', '14'],
    ])
    fireEvent.click(market)
    expect(openMarket).toHaveBeenCalledOnce()
    expect(screen.queryByRole('menuitem', { name: 'Market' })).toBeNull()
  })
})
