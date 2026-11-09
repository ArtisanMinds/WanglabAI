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

function mount(preset: 'minimal' | 'standard', locale: 'en' | 'zh' = 'en', enabled = false) {
  let catalog: readonly SessionToolChoice[] = [
    { name: 'read', description: '', enabled: true, required: true },
    { name: 'web_search', description: '', enabled: true, required: preset === 'standard' },
    { name: 'web_fetch', description: '', enabled: true, required: preset === 'standard' },
    { name: 'generate_image', description: '', enabled, required: false },
    ...(preset === 'standard' ? [{ name: 'subagent', description: '', enabled: true, required: false, group: 'subagents' as const }] : []),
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
  // Unused framework props are outside this menu's presentation fixture.
  const props = { sessionId, useSession: selector => selector(session), useInput: selector => selector(input),
    useProjection: (_key, selector) => selector?.(undefined),
    useSessions: selector => selector(state), listTools, selectTools,
    insertGoal: () => true, t: makeTranslate(locale === 'en' ? en : zh) } as Props
  const view = render(<ExtensionControl {...props} />)
  const open = async () => {
    fireEvent.click(screen.getByRole('button', { name: locale === 'en' ? 'Extensions' : '拓展' }))
    const item = screen.getByRole<HTMLButtonElement>('menuitemcheckbox', { name: locale === 'en' ? 'Image generation' : '生图' })
    await waitFor(() => { expect(item.getAttribute('aria-disabled')).toBe('false') })
    return item
  }
  return { view, props, selectTools, listTools, open }
}

describe('image generation extension', () => {
  it.each(['minimal', 'standard'] as const)('toggles in %s while preserving selected tools and delegation consent', async preset => {
    const fixture = mount(preset)
    fireEvent.click(await fixture.open())
    const selected = ['read', 'web_search', 'web_fetch', 'generate_image', ...(preset === 'standard' ? ['subagent'] : [])]
    await waitFor(() => { expect(fixture.selectTools).toHaveBeenCalledWith(selected) })
    const item = screen.getByRole<HTMLButtonElement>('menuitemcheckbox', { name: 'Image generation' })
    await waitFor(() => { expect(item.getAttribute('aria-disabled')).toBe('false') })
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
    fireEvent.click(screen.getByRole('menuitemcheckbox', { name: 'Image generation' }))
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
    await waitFor(() => { expect(item.getAttribute('aria-disabled')).toBe('false') })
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
    const item = screen.getByRole('menuitemcheckbox', { name: 'Image generation' })
    await waitFor(() => { expect(item.getAttribute('aria-disabled')).toBe('false') })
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
    const item = screen.getByRole<HTMLButtonElement>('menuitemcheckbox', { name: 'Image generation' })
    expect(item.getAttribute('aria-disabled')).toBe('true')
    expect(item.getAttribute('aria-description')).toBe('Available after the current response finishes')
    fireEvent.click(item)
    expect(fixture.selectTools).not.toHaveBeenCalled()
    fixture.view.rerender(<ExtensionControl {...fixture.props} />)
    expect(item.getAttribute('aria-disabled')).toBe('false')
  })
})

describe('independent Fetch extension', () => {
  it('shows loaded model defaults before the first binding and follows model metadata changes without requests', async () => {
    vi.stubGlobal('__DSH_EMBEDDED__', true)
    vi.stubGlobal('__DSH_SESSION_ID__', sessionId)
    vi.stubGlobal('__DSH_MODEL_IDENTITY__', { webToolDefaults: { fetch: false } })
    const fixture = mount('minimal')
    await fixture.open()
    const item = screen.getByRole('menuitemcheckbox', { name: 'Fetch' })
    expect(item.getAttribute('aria-checked')).toBe('false')
    vi.stubGlobal('__DSH_MODEL_IDENTITY__', { webToolDefaults: { fetch: true } })
    fireEvent(window, new Event('wangh:model-metadata'))
    expect(item.getAttribute('aria-checked')).toBe('true')
    vi.stubGlobal('__DSH_MODEL_IDENTITY__', { webToolDefaults: { fetch: false } })
    fireEvent(window, new Event('wangh:model-metadata'))
    expect(item.getAttribute('aria-checked')).toBe('false')
    expect(fixture.listTools).toHaveBeenCalledOnce()
    expect(fixture.selectTools).not.toHaveBeenCalled()
  })

  it('retains an explicit Fetch off choice while loaded model defaults change', async () => {
    vi.stubGlobal('__DSH_EMBEDDED__', true)
    vi.stubGlobal('__DSH_SESSION_ID__', sessionId)
    vi.stubGlobal('__DSH_MODEL_IDENTITY__', { webToolDefaults: { fetch: true } })
    const fixture = mount('minimal')
    await fixture.open()
    const item = screen.getByRole('menuitemcheckbox', { name: 'Fetch' })
    fireEvent.click(item)
    await waitFor(() => { expect(item.getAttribute('aria-disabled')).toBe('false') })
    expect(fixture.selectTools).toHaveBeenCalledWith(['read', 'web_search'], undefined, { fetch: false })
    for (const fetch of [false, true]) {
      vi.stubGlobal('__DSH_MODEL_IDENTITY__', { webToolDefaults: { fetch } })
      fireEvent(window, new Event('wangh:model-metadata'))
      expect(item.getAttribute('aria-checked')).toBe('false')
    }
    expect(fixture.listTools).toHaveBeenCalledOnce()
    expect(fixture.selectTools).toHaveBeenCalledOnce()
  })

  it('toggles Fetch in Chat without changing Search and restores the saved off choice', async () => {
    const fixture = mount('minimal')
    await fixture.open()
    const item = screen.getByRole('menuitemcheckbox', { name: 'Fetch' })
    expect(item.getAttribute('aria-checked')).toBe('true')
    fireEvent.click(item)
    const expected = ['read', 'web_search']
    await waitFor(() => { expect(fixture.selectTools).toHaveBeenCalledWith(expected, undefined, { fetch: false }) })
    await waitFor(() => { expect(item.getAttribute('aria-disabled')).toBe('false') })
    expect(item.getAttribute('aria-checked')).toBe('false')
    fixture.view.unmount()
    render(<ExtensionControl {...fixture.props} />)
    await fixture.open()
    expect(screen.getByRole('menuitemcheckbox', { name: 'Fetch' }).getAttribute('aria-checked')).toBe('false')
  })

  it.each(['en', 'zh'] as const)('omits the Fetch switch from Work in %s while preserving the required tool', async (locale) => {
    vi.stubGlobal('__DSH_EMBEDDED__', true)
    vi.stubGlobal('__DSH_SESSION_ID__', sessionId)
    vi.stubGlobal('__DSH_MODEL_IDENTITY__', { webToolDefaults: { fetch: false } })
    const fixture = mount('standard', locale)
    const image = await fixture.open()
    expect(screen.queryByRole('menuitemcheckbox', { name: locale === 'en' ? 'Fetch' : '抓取' })).toBeNull()
    fireEvent.click(image)
    await waitFor(() => { expect(fixture.selectTools).toHaveBeenCalledWith(['read', 'web_search', 'web_fetch', 'generate_image', 'subagent']) })
  })

  it('keeps Fetch enabled when Search is switched off', async () => {
    const fixture = mount('minimal', 'zh')
    await fixture.open()
    fireEvent.click(screen.getByRole('menuitemcheckbox', { name: '搜索' }))
    await waitFor(() => { expect(fixture.selectTools).toHaveBeenCalledWith(['read', 'web_fetch']) })
    expect(screen.getByRole('menuitemcheckbox', { name: '抓取' }).getAttribute('aria-checked')).toBe('true')
  })
})

describe('market extension', () => {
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
