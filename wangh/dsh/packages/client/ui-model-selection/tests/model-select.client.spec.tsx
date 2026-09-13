// @vitest-environment jsdom
import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import type { ModelSelection } from '@deepseek-ai/dsh-api-remotes/client'
import { createSnapshotStore } from '@deepseek-ai/dsh-client-runtime/client'
import type { ComponentProps } from 'react'
import type { ModelDirectoryState } from '../src/client/directory.ts'
import { ModelSelect } from '../src/client/ModelSelect.tsx'
import { zh } from '../src/client/locales.ts'
import { zh as commonZh } from '@deepseek-ai/dsh-client-locale/src/locales/zh.ts'

// The seat's key domain is model ∪ common; the stub mirrors the real lookup
// chain: package dictionary, then common vocabulary, then the key.
const t: ComponentProps<typeof ModelSelect>['t'] = (key, params) => {
  const template = (zh as Record<string, string>)[key]
    ?? (commonZh as Record<string, string>)[key]
    ?? key
  return params === undefined
    ? template
    : template.replace(/\{(\w+)\}/g, (match, name: string) => name in params ? String(params[name]) : match)
}

const reasoning = {
  efforts: [
    { id: 'off', name: 'Off' },
    { id: 'high', name: 'High' },
    { id: 'max', name: 'Max', description: 'Largest budget' },
  ],
  defaultEffort: 'high',
}

function state(overrides: Partial<ModelDirectoryState> = {}): ModelDirectoryState {
  return {
    // The session reports the persisted user choice after first selection.
    current: { provider: 'deepseek-official', model: 'deepseek-v4-flash', reasoningEffort: 'high' },
    routable: true,
    groups: [{
      id: 'deepseek-official',
      name: 'DeepSeek',
      models: [{ id: 'deepseek-v4-flash', name: 'DeepSeek-V4-Flash', reasoning }],
    }],
    failures: [],
    status: 'ready',
    error: null,
    ...overrides,
  }
}

afterEach(() => {
  cleanup()
  vi.restoreAllMocks()
})

describe('image model controls', () => {
  it('uses 1K and automatic ratio by default, then preserves each selected option without thinking', async () => {
    const directory = createSnapshotStore(state({
      current: { provider: 'Image', model: 'grok-image', reasoningEffort: 'high' },
      groups: [{ id: 'Image', name: 'Image', models: [{
        id: 'grok-image', name: 'Grok Image', isImageModel: true, reasoning,
        imageGeneration: { resolutions: ['1K', '2K'], aspectRatios: ['auto', '1:1', '16:9'] },
      }] }],
    }))
    const select = vi.fn(async (selection: ModelSelection) => {
      directory.set({ ...directory.getSnapshot(), current: selection })
      return true
    })
    render(<ModelSelect locked={false} available directory={directory} load={vi.fn()} select={select} t={t} />)
    expect(screen.getByRole('button', { name: /选择模型/ }).textContent).toContain('1K')
    fireEvent.click(screen.getByRole('button', { name: /选择模型/ }))
    expect(screen.queryByRole('menuitem', { name: /思考/ })).toBeNull()
    fireEvent.click(screen.getByRole('menuitem', { name: /质量/ }))
    expect(screen.queryByRole('menuitemradio', { name: '4K' })).toBeNull()
    fireEvent.click(screen.getByRole('menuitemradio', { name: '2K' }))
    await waitFor(() => expect(select).toHaveBeenLastCalledWith({
      provider: 'Image', model: 'grok-image', imageGeneration: { resolution: '2K', aspectRatio: 'auto' },
    }))
    await waitFor(() => expect(screen.queryByRole('menuitemradio', { name: '2K' })).toBeNull())
    expect(screen.getByRole('menu')).toBeTruthy()
    fireEvent.click(screen.getByRole('menuitem', { name: /比例/ }))
    fireEvent.click(screen.getByRole('menuitemradio', { name: '16:9' }))
    await waitFor(() => expect(select).toHaveBeenLastCalledWith({
      provider: 'Image', model: 'grok-image', imageGeneration: { resolution: '2K', aspectRatio: '16:9' },
    }))
    await waitFor(() => expect(screen.getByRole('menuitem', { name: /比例/ })).toBeTruthy())
    fireEvent.mouseDown(document.body)
    expect(screen.queryByRole('menu')).toBeNull()
  })
})

describe('ModelSelect reasoning effort', () => {
  it('uses the directory freshness window on mount and menu reopen', () => {
    const load = vi.fn()
    render(<ModelSelect
      locked={false}
      available
      directory={createSnapshotStore(state())}
      load={load}
      select={vi.fn().mockResolvedValue(true)}
      t={t}
    />)

    expect(load).toHaveBeenCalledExactlyOnceWith()
    fireEvent.click(screen.getByRole('button', { name: /选择模型|当前/ }))
    expect(load).toHaveBeenCalledTimes(2)
    expect(load).toHaveBeenLastCalledWith(false)
  })

  it('loads the default model again after the resident directory is reset for a new chat', () => {
    const load = vi.fn()
    const directory = createSnapshotStore(state())
    render(<ModelSelect
      locked={false}
      available
      directory={directory}
      load={load}
      select={vi.fn().mockResolvedValue(true)}
      t={t}
    />)
    act(() => { directory.set(state({ current: null, groups: [], status: 'idle' })) })
    expect(load).toHaveBeenCalledTimes(2)
    expect(load).toHaveBeenLastCalledWith()
  })

  it('opens at the current model, preserves manual scrolling through refresh, and repositions on reopen', () => {
    const directory = createSnapshotStore(state({
      current: { provider: 'provider', model: 'model-18' },
      pinnedModels: ['model-0'],
      groups: [{ id: 'provider', name: 'Provider', models: Array.from({ length: 24 }, (_, index) => ({
        id: `model-${index}`, name: `Model ${index}`,
      })) }],
    }))
    vi.spyOn(HTMLElement.prototype, 'getBoundingClientRect').mockImplementation(function (this: HTMLElement) {
      return DOMRect.fromRect(this.getAttribute('aria-label') === 'Model 18'
        ? { x: 0, y: 900, width: 320, height: 40 }
        : { x: 0, y: 0, width: 320, height: 280 })
    })
    vi.spyOn(HTMLElement.prototype, 'clientHeight', 'get').mockReturnValue(280)
    render(<ModelSelect locked={false} available directory={directory} load={vi.fn()}
      select={vi.fn().mockResolvedValue(true)} t={t} />)

    const trigger = screen.getByRole('button', { name: /选择模型/ })
    fireEvent.click(trigger)
    fireEvent.click(screen.getByRole('menuitem', { name: /模型/ }))
    const selected = screen.getByRole('menuitemradio', { name: 'Model 18' })
    const list = selected.closest('[role="group"]')!.parentElement!
    expect(list.scrollTop).toBe(780)
    expect(document.documentElement.scrollTop).toBe(0)
    fireEvent.keyDown(selected, { key: 'ArrowDown' })
    expect(document.activeElement).toBe(selected)
    fireEvent.keyDown(selected, { key: 'ArrowDown' })
    expect(document.activeElement).toBe(screen.getByRole('menuitemradio', { name: 'Model 19' }))

    list.scrollTop = 100
    act(() => { directory.set({ ...directory.getSnapshot(), groups: [...directory.getSnapshot().groups] }) })
    expect(list.scrollTop).toBe(100)
    fireEvent.click(trigger)
    fireEvent.click(trigger)
    fireEvent.click(screen.getByRole('menuitem', { name: /模型/ }))
    expect(screen.getByRole('menuitemradio', { name: 'Model 18' }).closest('[role="group"]')!.parentElement!.scrollTop).toBe(780)
  })

  it('positions the selected model when a cold directory finishes loading', () => {
    const directory = createSnapshotStore(state({ current: null, groups: [], status: 'loading' }))
    vi.spyOn(HTMLElement.prototype, 'getBoundingClientRect').mockImplementation(function (this: HTMLElement) {
      return DOMRect.fromRect(this.getAttribute('role') === 'menuitemradio'
        ? { x: 0, y: 800, width: 320, height: 40 }
        : { x: 0, y: 0, width: 320, height: 280 })
    })
    vi.spyOn(HTMLElement.prototype, 'clientHeight', 'get').mockReturnValue(280)
    render(<ModelSelect locked={false} available directory={directory} load={vi.fn()}
      select={vi.fn().mockResolvedValue(true)} t={t} />)
    fireEvent.click(screen.getByRole('button', { name: /选择模型/ }))
    fireEvent.click(screen.getByRole('menuitem', { name: /模型/ }))
    act(() => { directory.set(state()) })
    expect(screen.getByRole('menuitemradio', { name: 'DeepSeek-V4-Flash' }).closest('[role="group"]')!.parentElement!.scrollTop).toBe(680)
  })

  it('loads a cold directory once on mount', () => {
    const load = vi.fn()
    const directory = createSnapshotStore(state({ current: null, groups: [], status: 'idle' }))
    const view = render(<ModelSelect
      locked={false}
      available
      directory={directory}
      load={load}
      select={vi.fn().mockResolvedValue(true)}
      t={t}
    />)

    expect(load).toHaveBeenCalledTimes(1)
    view.rerender(<ModelSelect
      locked={false}
      available
      directory={directory}
      load={vi.fn()}
      select={vi.fn().mockResolvedValue(true)}
      t={t}
    />)
    expect(load).toHaveBeenCalledTimes(1)
  })

  it('loads a stale warm directory whose current model is no longer advertised', () => {
    const load = vi.fn()
    render(<ModelSelect
      locked={false}
      available
      directory={createSnapshotStore(state({
        current: { provider: 'deepseek-official', model: 'removed-model' },
      }))}
      load={load}
      select={vi.fn().mockResolvedValue(true)}
      t={t}
    />)

    expect(load).toHaveBeenCalledTimes(1)
  })

  it('hydrates a warm current model whose native capabilities are missing', () => {
    const load = vi.fn()
    render(<ModelSelect
      locked={false}
      available
      directory={createSnapshotStore(state({
        current: { provider: 'deepseek-official', model: 'deepseek-v4-flash' },
        groups: [{
          id: 'deepseek-official',
          name: 'DeepSeek',
          models: [{ id: 'deepseek-v4-flash', name: 'DeepSeek-V4-Flash' }],
        }],
      }))}
      load={load}
      select={vi.fn().mockResolvedValue(true)}
      t={t}
    />)

    expect(load).toHaveBeenCalledTimes(1)
  })

  it('renders adapter metadata and submits the effort as part of the session selection', async () => {
    const directory = createSnapshotStore<ModelDirectoryState>(state())
    const select = vi.fn(async (selection: ModelSelection) => {
      directory.set(state({ current: selection }))
      return true
    })
    render(<ModelSelect
      locked={false}
      available
      directory={directory}
      load={vi.fn()}
      select={select}
      t={t}
    />)

    const trigger = screen.getByRole('button', {
      name: '选择模型，当前 DeepSeek-V4-Flash，推理等级 High',
    })
    fireEvent.click(trigger)
    fireEvent.click(screen.getByRole('menuitem', { name: /推理等级/ }))
    expect(screen.getAllByRole('menuitemradio').map(item => item.textContent))
      .toEqual(['Off', 'High', 'MaxLargest budget'])

    fireEvent.click(screen.getByRole('menuitemradio', { name: /Max/ }))
    await waitFor(() => {
      expect(select).toHaveBeenCalledWith({
        provider: 'deepseek-official',
        model: 'deepseek-v4-flash',
        reasoningEffort: 'max',
      })
      expect(trigger.getAttribute('aria-label')).toBe('选择模型，当前 DeepSeek-V4-Flash，推理等级 Max')
      expect(screen.getByRole('menuitem', { name: /推理等级/ })).toBeTruthy()
    })
  })

  it('materializes the catalog default when the user has no prior choice', () => {
    const directory = createSnapshotStore(state({
      groups: [{
        id: 'provider',
        name: 'Provider',
        models: [{
          id: 'model',
          name: 'Model',
          reasoning: {
            efforts: [{ id: 'standard', name: 'Standard' }],
            defaultEffort: 'standard',
          },
        }],
      }],
      current: { provider: 'provider', model: 'model' },
    }))
    render(<ModelSelect
      locked={false}
      available
      directory={directory}
      load={vi.fn()}
      select={vi.fn().mockResolvedValue(true)}
      t={t}
    />)

    fireEvent.click(screen.getByRole('button', { name: '选择模型，当前 Model，推理等级 Standard' }))
    fireEvent.click(screen.getByRole('menuitem', { name: /推理等级/ }))
    expect(screen.getAllByRole('menuitemradio').map(item => item.textContent))
      .toEqual(['Standard'])
  })

  it('ignores a preferred effort that the selected model does not support', async () => {
    const directory = createSnapshotStore(state({
      groups: [{
        id: 'provider',
        name: 'Provider',
        models: [
          { id: 'current', name: 'Current' },
          {
            id: 'next',
            name: 'Next',
            preferredReasoningEffort: 'low',
            reasoning: {
              efforts: [{ id: 'high', name: 'High' }],
              defaultEffort: 'high',
            },
          },
        ],
      }],
      current: { provider: 'provider', model: 'current' },
    }))
    const select = vi.fn().mockResolvedValue(true)
    render(<ModelSelect
      locked={false}
      available
      directory={directory}
      load={vi.fn()}
      select={select}
      t={t}
    />)

    fireEvent.click(screen.getByRole('button', { name: /选择模型|当前/ }))
    fireEvent.click(screen.getByRole('menuitem', { name: /模型/ }))
    fireEvent.click(screen.getByRole('menuitemradio', { name: 'Next' }))

    await waitFor(() => {
      expect(select).toHaveBeenCalledWith({
        provider: 'provider',
        model: 'next',
        reasoningEffort: 'high',
      })
      expect(screen.getByRole('menuitem', { name: /模型/ })).toBeTruthy()
    })
  })

  it('does not reopen or steal focus when an accepted selection finishes after dismissal', async () => {
    let accept!: (accepted: boolean) => void
    const directory = createSnapshotStore(state())
    render(<><ModelSelect locked={false} available directory={directory} load={vi.fn()}
      select={() => new Promise<boolean>(resolve => { accept = resolve })} t={t} />
      <button type="button">Outside</button></>)
    fireEvent.click(screen.getByRole('button', { name: /选择模型/ }))
    fireEvent.click(screen.getByRole('menuitem', { name: /推理等级/ }))
    fireEvent.click(screen.getByRole('menuitemradio', { name: /Max/ }))
    const outside = screen.getByRole('button', { name: 'Outside' })
    fireEvent.mouseDown(outside)
    outside.focus()
    await act(async () => { accept(true) })
    expect(screen.queryByRole('menu')).toBeNull()
    expect(document.activeElement).toBe(outside)
  })

  it('prompts for a selection when the current model is no longer advertised', () => {
    const directory = createSnapshotStore(state({
      current: { provider: 'deepseek-official', model: 'removed-model' },
    }))
    const select = vi.fn().mockResolvedValue(true)
    render(<ModelSelect
      locked={false}
      available
      directory={directory}
      load={vi.fn()}
      select={select}
      t={t}
    />)

    const trigger = screen.getByRole('button', { name: '选择模型' })
    expect(trigger.textContent).toContain('选择模型')
    fireEvent.click(trigger)
    expect(screen.queryByRole('menuitem', { name: /推理等级/ })).toBeNull()
    fireEvent.click(screen.getByRole('menuitem', { name: /模型/ }))
    expect(screen.queryByText('removed-model')).toBeNull()
    expect(screen.getByRole('menuitemradio', { name: 'DeepSeek-V4-Flash' })).toBeTruthy()
  })

  it('announces a rejected selection as a transient toast and keeps the in-menu strip for loads', async () => {
    const groups = [{
      id: 'deepseek-official',
      name: 'DeepSeek',
      models: [
        { id: 'deepseek-v4-flash', name: 'DeepSeek-V4-Flash', reasoning },
        { id: 'deepseek-v4-pro', name: 'DeepSeek-V4-Pro' },
      ],
    }]
    const directory = createSnapshotStore<ModelDirectoryState>(state({ groups }))
    const select = vi.fn(async () => {
      directory.set(state({ groups, status: 'error', error: 'model-unavailable: session already contains images' }))
      return false
    })
    render(<ModelSelect
      locked={false}
      available
      directory={directory}
      load={vi.fn()}
      select={select}
      t={t}
    />)

    fireEvent.click(screen.getByRole('button', { name: /选择模型|当前/ }))
    fireEvent.click(screen.getByRole('menuitem', { name: /模型/ }))
    fireEvent.click(screen.getByRole('menuitemradio', { name: /DeepSeek-V4-Pro/ }))
    const toast = await screen.findByRole('alert')
    expect(toast.textContent).toContain('模型操作失败：model-unavailable: session already contains images')
    // The selection failure does not render the in-menu load strip (no Retry).
    expect(screen.queryByRole('button', { name: '重试' })).toBeNull()
  })

  it('shows configured input and output modalities and updates them with the directory', () => {
    const directory = createSnapshotStore<ModelDirectoryState>(state({
      groups: [{
        id: 'deepseek-official',
        name: 'DeepSeek',
        models: [
          { id: 'vision', name: 'Vision', inputModalities: ['text', 'image', 'video'], outputModalities: ['text'] },
          { id: 'text', name: 'Text', inputModalities: ['text'], outputModalities: ['text'] },
          { id: 'unknown', name: 'Unknown' },
          { id: 'paint', name: 'Painter', isImageModel: true, outputModalities: ['image'] },
        ],
      }],
    }))
    render(<ModelSelect
      locked={false}
      available
      directory={directory}
      load={vi.fn()}
      select={vi.fn().mockResolvedValue(true)}
      t={t}
    />)

    fireEvent.click(screen.getByRole('button', { name: /选择模型|当前/ }))
    fireEvent.click(screen.getByRole('menuitem', { name: /模型/ }))
    const visionRow = screen.getByRole('menuitemradio', { name: /Vision/ })
    expect(visionRow.querySelector('img')).toBeNull()
    expect(within(visionRow).getByRole('img', { name: '输入: 图片' })).toBeTruthy()
    expect(within(visionRow).queryByRole('img', { name: /视频/ })).toBeNull()
    expect(within(visionRow).getByRole('img', { name: '输出: 图片 (不支持)' })).toBeTruthy()
    expect(within(screen.getByRole('menuitemradio', { name: /Painter/ }))
      .getByRole('img', { name: '输出: 图片' })).toBeTruthy()
    expect(within(screen.getByRole('menuitemradio', { name: 'Text' }))
      .getByRole('img', { name: '输入: 图片 (不支持)' })).toBeTruthy()
    expect(within(screen.getByRole('menuitemradio', { name: 'Unknown' }))
      .queryByRole('img', { name: /视频/ })).toBeNull()
    act(() => {
      directory.set(state({ groups: [{ id: 'deepseek-official', name: 'DeepSeek', models: [
        { id: 'vision', name: 'Vision', inputModalities: ['text'], outputModalities: ['text', 'image'] },
      ] }] }))
    })
    const updated = within(screen.getByRole('menuitemradio', { name: 'Vision' }))
    expect(updated.queryByRole('img', { name: /视频/ })).toBeNull()
    expect(updated.getByRole('img', { name: '输出: 图片' })).toBeTruthy()
  })

  it.each([
    [{ mode: 'tokens', input: 3, output: 15 }, '输入 3 | 输出 15', '每百万 tokens'],
    [{ mode: 'request', request: 1 }, '输入 0 | 输出 1', '每次'],
    [{ mode: 'unavailable' }, '价格暂不可用', '价格暂不可用'],
  ] as const)('shows the published base price in the model preview: %j', async (price, amount, unit) => {
    render(<ModelSelect locked={false} available
      directory={createSnapshotStore(state({ groups: [{ id: 'google', name: 'Google', models: [
        { id: 'pro', name: 'Gemini Pro', description: 'Model description', inputModalities: ['text', 'image'], price },
      ] }] }))}
      load={vi.fn()} select={vi.fn().mockResolvedValue(true)} t={t} />)
    fireEvent.click(screen.getByRole('button', { name: /选择模型|当前/ }))
    fireEvent.click(screen.getByRole('menuitem', { name: /模型/ }))
    fireEvent.pointerEnter(screen.getByRole('menuitemradio', { name: 'Gemini Pro' }))
    await waitFor(() => { expect(screen.getByText('Model description')).toBeTruthy() })
    const preview = screen.getByText('Model description').parentElement
    expect(preview?.textContent).toContain(amount)
    expect(preview?.textContent).toContain(unit)
    expect(preview?.textContent).not.toMatch(/支持|USD|\$/)
  })

  it('keeps warm choices selectable without a loading row during refresh', async () => {
    const directory = createSnapshotStore(state({
      status: 'loading',
      groups: [{
        id: 'deepseek-official',
        name: 'DeepSeek',
        models: [
          { id: 'deepseek-v4-flash', name: 'DeepSeek-V4-Flash', reasoning },
          { id: 'deepseek-v4-pro', name: 'DeepSeek-V4-Pro' },
        ],
      }],
    }))
    const select = vi.fn().mockResolvedValue(true)
    render(<ModelSelect
      locked={false}
      available
      directory={directory}
      load={vi.fn()}
      select={select}
      t={t}
    />)

    fireEvent.click(screen.getByRole('button', { name: /选择模型|当前/ }))
    fireEvent.click(screen.getByRole('menuitem', { name: /模型/ }))
    expect(screen.queryByText('加载中…')).toBeNull()
    const choice = screen.getByRole('menuitemradio', { name: 'DeepSeek-V4-Pro' })
    expect(choice).toHaveProperty('disabled', false)
    fireEvent.click(choice)
    await waitFor(() => {
      expect(select).toHaveBeenCalledWith({
        provider: 'deepseek-official',
        model: 'deepseek-v4-pro',
      })
    })
  })

  it('shows loading when no model choices are available', () => {
    const directory = createSnapshotStore(state({
      current: null,
      groups: [],
      status: 'loading',
    }))
    render(<ModelSelect
      locked={false}
      available
      directory={directory}
      load={vi.fn()}
      select={vi.fn().mockResolvedValue(true)}
      t={t}
    />)

    fireEvent.click(screen.getByRole('button', { name: /选择模型/ }))
    fireEvent.click(screen.getByRole('menuitem', { name: /模型/ }))
    expect(screen.getByText(/刷新模型列表/)).toBeTruthy()
  })

  it('loads one group icon and keeps text model rows and trigger free of avatars', () => {
    const groupIcon = 'data:image/png;base64,Z3JvdXA='
    const modelIcon = 'data:image/png;base64,bW9kZWw='
    const directory = createSnapshotStore<ModelDirectoryState>(state({
      groups: [{
        id: 'xai',
        name: 'Grok',
        iconUrl: groupIcon,
        models: [{ id: 'grok-4.2', name: 'Grok 4.2', iconUrl: modelIcon }],
      }],
      current: { provider: 'xai', model: 'grok-4.2' },
    }))
    render(<ModelSelect
      locked={false}
      available
      directory={directory}
      load={vi.fn()}
      select={vi.fn().mockResolvedValue(true)}
      t={t}
    />)

    const trigger = screen.getByRole('button', { name: '选择模型，当前 Grok 4.2' })
    expect(trigger.querySelector('img')).toBeNull()

    fireEvent.click(trigger)
    fireEvent.click(screen.getByRole('menuitem', { name: /模型/ }))
    const heading = screen.getByText('Grok', { exact: true }).closest('[role="group"]')
    const row = screen.getByRole('menuitemradio', { name: 'Grok 4.2' })
    expect(heading?.querySelector('img')?.getAttribute('src')).toBe(groupIcon)
    expect(heading?.querySelector('img')?.getAttribute('loading')).toBe('lazy')
    expect(row.querySelector('img')).toBeNull()
  })

  it('does not render a fallback letter behind a transparent catalog icon', () => {
    const iconUrl = 'data:image/png;base64,iVBORw0KGgo='
    const directory = createSnapshotStore<ModelDirectoryState>(state({
      groups: [{
        id: 'xai',
        name: 'Grok',
        iconUrl,
        models: [{ id: 'grok-4.2', name: 'Grok 4.2', iconUrl }],
      }],
      current: { provider: 'xai', model: 'grok-4.2' },
    }))
    render(<ModelSelect
      locked={false}
      available
      directory={directory}
      load={vi.fn()}
      select={vi.fn().mockResolvedValue(true)}
      t={t}
    />)

    expect(screen.getByRole('button', { name: '选择模型，当前 Grok 4.2' }).querySelector('img')).toBeNull()
    fireEvent.click(screen.getByRole('button', { name: '选择模型，当前 Grok 4.2' }))
    fireEvent.click(screen.getByRole('menuitem', { name: /模型/ }))
    const modelIcon = screen.getByRole('group', { name: 'Grok' })
      .querySelector('img')?.parentElement
    expect(modelIcon?.textContent).toBe('')
  })

  it('visually merges equal administrator tags while preserving each provider route', async () => {
    const directory = createSnapshotStore<ModelDirectoryState>(state({
      groups: [
        {
          id: 'anthropic-primary',
          name: 'Anthropic primary',
          label: 'Claude',
          models: [{ id: 'opus-4.6', name: 'Claude Opus 4.6', description: 'Long tasks' }],
        },
        {
          id: 'anthropic-secondary',
          name: 'Anthropic secondary',
          models: [{
            id: 'opus-4.8',
            name: 'Claude Opus 4.8',
            description: 'Latest general model',
            groupLabel: 'claude',
          }],
        },
      ],
      current: { provider: 'anthropic-primary', model: 'opus-4.6' },
    }))
    const select = vi.fn().mockResolvedValue(true)
    render(<ModelSelect
      locked={false}
      available
      directory={directory}
      load={vi.fn()}
      select={select}
      t={t}
    />)

    fireEvent.click(screen.getByRole('button', { name: /选择模型|当前/ }))
    fireEvent.click(screen.getByRole('menuitem', { name: /模型/ }))

    expect(screen.getAllByText('Claude', { exact: true })).toHaveLength(1)
    expect(screen.queryByText('Long tasks')).toBeNull()
    expect(screen.queryByText('Latest general model')).toBeNull()
    fireEvent.click(screen.getByRole('menuitemradio', { name: 'Claude Opus 4.8' }))
    await waitFor(() => {
      expect(select).toHaveBeenCalledWith({
        provider: 'anthropic-secondary',
        model: 'opus-4.8',
      })
    })
  })

  it('renders no Agent-bound control for an addressed subagent session', () => {
    const load = vi.fn()
    render(<ModelSelect
      locked={false}
      available={false}
      directory={createSnapshotStore(state())}
      load={load}
      select={vi.fn().mockResolvedValue(false)}
      t={t}
    />)

    expect(screen.queryByRole('button')).toBeNull()
    expect(load).not.toHaveBeenCalled()
  })
})
