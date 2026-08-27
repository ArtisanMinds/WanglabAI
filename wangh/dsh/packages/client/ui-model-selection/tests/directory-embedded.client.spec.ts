// @vitest-environment jsdom
import { afterEach, describe, expect, it, vi } from 'vitest'
import type { SessionId } from '@deepseek-ai/dsh-api-remotes/client'
import { ModelDirectory } from '../src/client/directory.ts'

interface EmbeddedWindow extends Window {
  __DSH_EMBEDDED__?: unknown
  __DSH_SESSION_ID__?: unknown
  __DSH_MODEL_ICON_URL__?: unknown
  __DSH_MODEL_IDENTITY__?: unknown
}

describe('embedded model directory bootstrap', () => {
  const originalParent = Object.getOwnPropertyDescriptor(window, 'parent')
  afterEach(() => {
    vi.restoreAllMocks()
    const target = window as EmbeddedWindow
    delete target.__DSH_EMBEDDED__
    delete target.__DSH_SESSION_ID__
    delete target.__DSH_MODEL_ICON_URL__
    delete target.__DSH_MODEL_IDENTITY__
    if (originalParent !== undefined) Object.defineProperty(window, 'parent', originalParent)
  })

  it('publishes the complete current identity after the authoritative load', async () => {
    const target = window as EmbeddedWindow
    target.__DSH_EMBEDDED__ = true
    target.__DSH_SESSION_ID__ = 'session-a'
    const postMessage = vi.fn()
    Object.defineProperty(window, 'parent', {
      configurable: true,
      value: { postMessage },
    })
    const models = vi.fn(() => Promise.resolve({
      result: {
        ok: true as const,
        value: {
          current: { provider: 'Openai', model: 'gpt-5', reasoningEffort: 'high' },
          routable: true,
          groups: [{
            id: 'Openai',
            name: 'Openai',
            label: 'Openai',
            models: [{
              id: 'gpt-5',
              name: 'GPT-5',
              groupLabel: 'Openai',
              iconUrl: `${window.location.origin}/api/v1/models/model/profile/image?id=gpt-5`,
              reasoning: {
                efforts: [{ id: 'high', name: 'High' }],
                defaultEffort: 'high',
              },
            }],
          }],
          failures: [],
        },
      },
    }))
    const directory = new ModelDirectory(
      { models, selectModel: vi.fn() } as never,
      'session-a' as SessionId,
      () => true,
    )

    await directory.load()

    expect(target.__DSH_MODEL_IDENTITY__).toEqual({
      provider: 'Openai',
      model: 'gpt-5',
      name: 'GPT-5',
      groupLabel: 'Openai',
      reasoningEffort: 'high',
    })
    expect(target.__DSH_MODEL_ICON_URL__).toContain('id=gpt-5')
    expect(postMessage).toHaveBeenCalledWith({
      type: 'wangh:dsh:model-selected',
      modelId: 'gpt-5',
    }, window.location.origin)
  })
})
