// @vitest-environment jsdom
import { createElement } from 'react'
import { cleanup, fireEvent, render } from '@testing-library/react'
import { afterEach, expect, it, vi } from 'vitest'
import { agentForestOf } from '../../src/client/agentTree'
import { initialsOf } from '../../src/client/commsModel'
import { makeAgentGraph } from '../../src/client/components/agentGraph'
import { DICT_ZH } from '../../src/client/i18n'
import type { ClientCtx } from '../../src/client/services'
import { makeViewKit } from '../../src/client/viewkit'

afterEach(cleanup)

it('shows names and localized roles in cards and details, and opens the selected session by ID', () => {
  const rootId = '01-root-session'
  const childId = '02-named-session'
  const unnamedId = '03-unnamed-session'
  const forest = agentForestOf({ byId: {
    [rootId]: {},
    [childId]: { parentId: rootId, origin: 'subagent', title: childId, displayTitle: '论文校对' },
    [unnamedId]: { parentId: rootId, origin: 'subagent', title: unnamedId },
  } }, rootId)
  const openSession = vi.fn()
  const ctx = { get: (name: string) => name === 'uiWorkspace' ? { openSession } : null } as unknown as ClientCtx
  const kit = makeViewKit(key => DICT_ZH[key as keyof typeof DICT_ZH] ?? key)
  const Graph = makeAgentGraph(ctx, kit)
  const { container } = render(createElement(Graph, { sessionId: rootId, forest, team: null }))

  for (const [id, name] of [[rootId, 'Agent'], [childId, '论文校对'], [unnamedId, '子 Agent']] as const) {
    const card = container.querySelector<HTMLElement>(`[data-agent="${id}"]`)
    if (!card) throw new Error('Missing agent card')
    expect(card.querySelector('.lc-agent-label')?.textContent).toBe(name)
    expect(card.querySelector(`[title^="${name} ·"]`)?.textContent).toBe(initialsOf(name))
    fireEvent.mouseEnter(card)
    expect(container.querySelector('.lc-agents-inspector-name')?.textContent).toBe(name)
    expect(container.textContent).not.toContain(id)
    expect([...container.querySelectorAll('[title]')].some(el => el.getAttribute('title')?.includes(id))).toBe(false)
    if (id !== rootId) {
      fireEvent.click(card)
      expect(openSession).toHaveBeenLastCalledWith(id)
    }
  }
})
