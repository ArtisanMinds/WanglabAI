// @vitest-environment jsdom
import { afterEach, describe, expect, it, vi } from 'vitest'
import type { SessionId } from '@deepseek-ai/dsh-api-remotes/client'
import { ModelDirectory } from '../src/client/directory.ts'

interface EmbeddedWindow extends Window {
  __DSH_EMBEDDED__?: unknown
  __DSH_SESSION_ID__?: unknown
  __DSH_MODEL_ICON_URL__?: unknown
  __DSH_MODEL_IDENTITY__?: unknown
  __DSH_MODEL_DESCRIPTION__?: unknown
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
    delete target.__DSH_MODEL_DESCRIPTION__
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
      isImageModel: false,
    })
    expect(target.__DSH_MODEL_ICON_URL__).toContain('id=gpt-5')
    expect(postMessage).toHaveBeenCalledWith({
      type: 'wangh:dsh:model-selected',
      sessionId: 'session-a',
      modelId: 'gpt-5',
    }, window.location.origin)
  })

  it('preserves current metadata when the routable selection is absent from the advisory catalog', async () => {
    const target = window as EmbeddedWindow
    Object.assign(target, {
      __DSH_EMBEDDED__: true,
      __DSH_SESSION_ID__: 'session-a',
      __DSH_MODEL_ICON_URL__: `${window.location.origin}/api/v1/models/model/profile/image?id=retired`,
      __DSH_MODEL_DESCRIPTION__: 'Retired but still routable',
      __DSH_MODEL_IDENTITY__: {
        provider: 'Openai',
        model: 'retired',
        name: 'GPT Retired',
        groupLabel: 'OpenAI',
      },
    })
    const models = vi.fn().mockResolvedValue({
      result: {
        ok: true,
        value: {
          current: { provider: 'Openai', model: 'retired' },
          routable: true,
          groups: [{
            id: 'Openai',
            name: 'OpenAI',
            models: [{ id: 'gpt-current', name: 'GPT Current' }],
          }],
          failures: [],
        },
      },
    })
    const directory = new ModelDirectory(
      { models, selectModel: vi.fn() },
      'session-a' as SessionId,
      () => true,
    )

    await directory.load()

    expect(target.__DSH_MODEL_IDENTITY__).toEqual({
      provider: 'Openai',
      model: 'retired',
      name: 'GPT Retired',
      groupLabel: 'OpenAI',
      isImageModel: false,
    })
    expect(target.__DSH_MODEL_ICON_URL__).toContain('id=retired')
    expect(target.__DSH_MODEL_DESCRIPTION__).toBe('Retired but still routable')
  })

  it('selects drawing through the same harness session and publishes its image identity', async () => {
    const target = window as EmbeddedWindow
    target.__DSH_EMBEDDED__ = true
    target.__DSH_SESSION_ID__ = 'session-a'
    const postMessage = vi.fn()
    Object.defineProperty(window, 'parent', { configurable: true, value: { postMessage } })
    const current = { provider: 'openai', model: 'gpt-5' }
    const selected = { provider: 'image', model: 'drawing' }
    const selectModel = vi.fn().mockResolvedValue({ result: { ok: true, value: { selected } } })
    const directory = new ModelDirectory({
      models: vi.fn().mockResolvedValue({ result: { ok: true, value: {
        current,
        routable: true,
        groups: [
          { id: 'openai', name: 'OpenAI', models: [{ id: 'gpt-5', name: 'GPT-5' }] },
          { id: 'image', name: 'Image', models: [{ id: 'drawing', name: 'Drawing', isImageModel: true }] },
        ],
        failures: [],
      } } }),
      selectModel,
    }, 'session-a' as SessionId, () => true)
    await directory.load()
    postMessage.mockClear()

    await directory.select({ provider: 'image', model: 'drawing' })

    expect(selectModel).toHaveBeenCalledWith({ sessionId: 'session-a', ...selected })
    expect(directory.store.getSnapshot().current).toEqual(selected)
    expect(target.__DSH_MODEL_IDENTITY__).toMatchObject({ ...selected, isImageModel: true })
    expect(postMessage).toHaveBeenCalledWith({
      type: 'wangh:dsh:model-selected', sessionId: 'session-a', modelId: 'drawing',
    }, window.location.origin)
  })
})
