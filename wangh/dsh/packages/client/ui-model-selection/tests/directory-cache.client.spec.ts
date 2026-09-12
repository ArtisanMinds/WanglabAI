// @vitest-environment jsdom
import { afterEach, describe, expect, it, vi } from 'vitest'
import type { IApiClient, ModelProviderGroup, ModelSelection, SessionId } from '@deepseek-ai/dsh-api-remotes/client'
import { RpcId } from '@deepseek-ai/dsh-client-connection/client'
import { ModelDirectory } from '../src/client/directory.ts'

const groups = [{
  id: 'Claude',
  name: 'Claude',
  label: 'Claude',
  models: [{
    id: 'sonnet',
    name: 'Claude Sonnet',
    groupLabel: 'Claude',
    reasoning: {
      efforts: [{ id: 'low', name: 'Low' }, { id: 'high', name: 'High' }, { id: 'max', name: 'Max' }],
      defaultEffort: 'high',
    },
  }],
}]

function installEmbedIdentity(reasoningEffort?: string): void {
  Object.assign(window, {
    __DSH_EMBEDDED__: true,
    __DSH_SESSION_ID__: 'session-a',
    __DSH_MODEL_DIRECTORY_CACHE_KEY__: 'user-a',
    __DSH_MODEL_DIRECTORY_REVISION__: 'catalog-a',
    __DSH_BOOT__: { rev: 'client-a', entries: [] },
    __DSH_MODEL_IDENTITY__: {
      provider: 'managed-sonnet',
      model: 'sonnet',
      name: 'Claude Sonnet',
      groupLabel: 'Claude',
      ...(reasoningEffort === undefined ? {} : { reasoningEffort }),
    },
  })
}

function sessions(): Pick<IApiClient['sessions'], 'models' | 'selectModel'> {
  let current: ModelSelection = { provider: 'Claude', model: 'sonnet' }
  return {
    models: async () => ({
      rpcId: RpcId('models'),
      result: { ok: true as const, value: { current, routable: true, groups, failures: [] } },
    }),
    selectModel: async (selection: ModelSelection & { sessionId: SessionId }) => {
      current = {
        provider: selection.provider,
        model: selection.model,
        ...(selection.reasoningEffort === undefined ? {} : { reasoningEffort: selection.reasoningEffort }),
      }
      return { rpcId: RpcId('select-model'), result: { ok: true as const, value: { selected: current } } }
    },
  } satisfies Pick<IApiClient['sessions'], 'models' | 'selectModel'>
}

afterEach(() => {
  window.localStorage.clear()
  Object.assign(window, {
    __DSH_EMBEDDED__: undefined,
    __DSH_SESSION_ID__: undefined,
    __DSH_MODEL_DIRECTORY_CACHE_KEY__: undefined,
    __DSH_MODEL_DIRECTORY_REVISION__: undefined,
    __DSH_BOOT__: undefined,
    __DSH_MODEL_IDENTITY__: undefined,
    __DSH_MODEL_ICON_URL__: undefined,
    __DSH_MODEL_ICON_URLS__: undefined,
    __DSH_MODEL_ICON_BY_ID__: undefined,
    __DSH_MODEL_DESCRIPTION__: undefined,
  })
})

describe('embedded model-directory warm cache', () => {
  it('shows a transport failure and permits a retry instead of remaining in loading', async () => {
    const api = sessions()
    const models = vi.spyOn(api, 'models').mockRejectedValueOnce(new Error('Unauthorized'))
    const directory = new ModelDirectory(api, 'session-a' as SessionId, () => true)
    await expect(directory.load()).rejects.toThrow('Unauthorized')
    expect(directory.store.getSnapshot()).toMatchObject({ status: 'error', error: 'Unauthorized' })
    await directory.load()
    expect(directory.store.getSnapshot().status).toBe('ready')
    expect(models).toHaveBeenCalledTimes(2)
  })

  it('does not expose an unverified bootstrap effort when no DSH catalog is cached', () => {
    installEmbedIdentity('low')

    const state = new ModelDirectory(
      sessions(),
      'session-a' as SessionId,
      () => true,
    ).store.getSnapshot()

    expect(state.current).toEqual({ provider: 'managed-sonnet', model: 'sonnet' })
  })

  it('renders cached groups immediately while refreshing the new session from the Host', async () => {
    installEmbedIdentity()
    const api = sessions()
    const models = vi.spyOn(api, 'models')
    const first = new ModelDirectory(api, 'session-a' as SessionId, () => true)
    await first.load()

    const directory = new ModelDirectory(api, 'session-b' as SessionId, () => true)
    const warm = directory.store.getSnapshot()
    expect(warm.groups).toEqual(groups)
    expect(warm.current).toEqual({ provider: 'Claude', model: 'sonnet', reasoningEffort: 'high' })
    expect(warm.status).toBe('idle')
    await directory.load()
    expect(models).toHaveBeenCalledTimes(2)
    expect(directory.store.getSnapshot().current).toEqual({ provider: 'Claude', model: 'sonnet' })
    await directory.load(true)
    expect(models).toHaveBeenCalledTimes(3)
  })

  it('writes the user-selected effort into the cached exact model', async () => {
    installEmbedIdentity()
    const api = sessions()
    const first = new ModelDirectory(api, 'session-a' as SessionId, () => true)
    await first.load()
    await first.select({ provider: 'Claude', model: 'sonnet', reasoningEffort: 'max' })
    installEmbedIdentity()

    const warm = new ModelDirectory(api, 'session-b' as SessionId, () => true).store.getSnapshot()
    expect(warm.current).toEqual({ provider: 'Claude', model: 'sonnet', reasoningEffort: 'max' })
  })

  it('reuses one parsed administrator directory across new-chat controllers', async () => {
    installEmbedIdentity()
    const api = sessions()
    const first = new ModelDirectory(api, 'session-a' as SessionId, () => true)
    await first.load()

    const second = new ModelDirectory(api, 'session-b' as SessionId, () => true)
    const third = new ModelDirectory(api, 'session-c' as SessionId, () => true)

    expect(third.store.getSnapshot().groups).toBe(second.store.getSnapshot().groups)
    expect(third.store.getSnapshot().groups).toEqual(groups)
  })

  it('preserves an opaque effort when the listed model has no reasoning metadata', async () => {
    installEmbedIdentity()
    const api = sessions()
    const catalogWithoutReasoning: ModelProviderGroup[] = [{
      id: 'Claude',
      name: 'Claude',
      label: 'Claude',
      models: [{ id: 'sonnet', name: 'Claude Sonnet', groupLabel: 'Claude' }],
    }]
    api.models = async () => ({
      rpcId: RpcId('models-no-reasoning'),
      result: {
        ok: true as const,
        value: {
          current: { provider: 'Claude', model: 'sonnet' },
          routable: true,
          groups: catalogWithoutReasoning,
          failures: [],
        },
      },
    })
    const selectModel = vi.spyOn(api, 'selectModel')
    const directory = new ModelDirectory(api, 'session-a' as SessionId, () => true)
    await directory.load()

    await directory.select({ provider: 'Claude', model: 'sonnet', reasoningEffort: 'low' })

    expect(selectModel).toHaveBeenLastCalledWith({
      sessionId: 'session-a',
      provider: 'Claude',
      model: 'sonnet',
      reasoningEffort: 'low',
    })
  })

  it('replaces a stale effort with the exact model default before selection', async () => {
    installEmbedIdentity()
    const api = sessions()
    const selectModel = vi.spyOn(api, 'selectModel')
    const directory = new ModelDirectory(api, 'session-a' as SessionId, () => true)
    await directory.load()

    await directory.select({ provider: 'Claude', model: 'sonnet', reasoningEffort: 'unsupported' })

    expect(selectModel).toHaveBeenLastCalledWith({
      sessionId: 'session-a',
      provider: 'Claude',
      model: 'sonnet',
      reasoningEffort: 'high',
    })
  })
  it('rejects a cache from another catalog revision', async () => {
    installEmbedIdentity()
    const api = sessions()
    const first = new ModelDirectory(api, 'session-a' as SessionId, () => true)
    await first.load()
    Object.assign(window, { __DSH_MODEL_DIRECTORY_REVISION__: 'catalog-b' })

    const cold = new ModelDirectory(api, 'session-b' as SessionId, () => true).store.getSnapshot()
    expect(cold.groups).toHaveLength(1)
    expect(cold.groups[0]?.models[0]).not.toHaveProperty('reasoning')
    expect(cold.current).toEqual({ provider: 'Claude', model: 'sonnet' })
  })
})
