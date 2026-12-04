// @vitest-environment jsdom
import { expect, it, vi } from 'vitest'
import { attachEmbeddedContextSettings, createContextSettings } from '../../src/client/settings.ts'

it('uses account preferences for the existing config card and releases its message listener', () => {
  const post = vi.spyOn(window.parent, 'postMessage').mockImplementation(() => {})
  const settings = createContextSettings()
  const detach = attachEmbeddedContextSettings(settings)
  const receive = (data: unknown, source: MessageEventSource = window.parent, origin = window.location.origin) => {
    window.dispatchEvent(new MessageEvent('message', { source, origin, data }))
  }
  const message = { type: 'wangh:dsh:preferences', 'dsh-context': {
    defaultPlacement: 'sidebar', defaultGranularity: 'turn', defaultTimelineMode: 'delta',
    defaultDeltaBase: 'turn', defaultToolSort: 'size', defaultFileSort: 'path', sessionPanelCard: 'hide',
  } }
  try {
    expect(settings.store.getSnapshot()).toMatchObject({ status: 'ready', writable: true, placement: 'all' })
    receive(message, null as unknown as MessageEventSource)
    receive(message, window.parent, 'https://other.example')
    expect(settings.defaultPlacement()).toBe('all')
    receive(message)
    expect(settings.store.getSnapshot()).toMatchObject({ placement: 'sidebar', granularity: 'turn', mode: 'delta',
      deltaBase: 'turn', toolSort: 'size', fileSort: 'path', sessionPanelCard: 'hide' })
    settings.set('defaultPlacement', 'all')
    expect(post).toHaveBeenLastCalledWith({ ...message, 'dsh-context': {
      ...message['dsh-context'], defaultPlacement: 'all',
    } }, window.location.origin)
    receive({ type: 'wangh:dsh:preferences', 'dsh-context': { defaultPlacement: 'invalid' } })
    expect(settings.store.getSnapshot()).toMatchObject({ placement: 'all', granularity: 'step', mode: 'total',
      deltaBase: 'step', toolSort: 'count', fileSort: 'lines', sessionPanelCard: 'show' })
    detach()
    receive(message)
    expect(settings.defaultPlacement()).toBe('all')
  } finally {
    detach()
    post.mockRestore()
  }
})
