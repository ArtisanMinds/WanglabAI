import { describe, expect, it, vi } from 'vitest'
import type { AgentPresetRoster } from '@deepseek-ai/dsh-agent-preset-registry/types'
import { AgentPresetSettingsController, createRosterReader } from '../src/client/settings-store.ts'
import { AgentPresetSectionController } from '../src/client/section-store.ts'
import { AgentPresetSeatController } from '../src/client/seat-store.ts'

const reply = (id: string): { ok: true; value: AgentPresetRoster } => ({
  ok: true, value: { presets: [{ id, isDefault: true }] },
})

describe('shared preset roster reads', () => {
  it('shares one pending request across all surfaces and reads again after settlement', async () => {
    const response = Promise.withResolvers<ReturnType<typeof reply>>()
    const list = vi.fn(() => response.promise)
    const ctx = { remote: { agentPresets: { list } } } as never
    const reader = createRosterReader(ctx)
    const settings = new AgentPresetSettingsController(ctx, reader)
    const section = new AgentPresetSectionController(ctx, reader)
    const seat = new AgentPresetSeatController(ctx, () => undefined, undefined, reader)
    const loading = Promise.all([settings.load(), section.load(), seat.load()])
    expect(list).toHaveBeenCalledOnce()
    response.resolve(reply('standard'))
    await loading
    expect(settings.store.getSnapshot().options).toEqual([{ id: 'standard' }])
    expect(section.store.getSnapshot().rows[0]?.id).toBe('standard')
    expect(seat.store.getSnapshot().current).toBe('standard')
    await reader.read()
    expect(list).toHaveBeenCalledTimes(2)
  })

  it.each(['settings', 'generation'] as const)('replaces late results after %s changes', async (change) => {
    const old = Promise.withResolvers<ReturnType<typeof reply>>()
    const next = Promise.withResolvers<ReturnType<typeof reply>>()
    const list = vi.fn().mockReturnValueOnce(old.promise).mockReturnValue(next.promise)
    let generation = 1
    const reader = createRosterReader({ remote: { agentPresets: { list } } } as never, () => generation)
    const previous = reader.read()
    if (change === 'settings') reader.invalidate()
    else generation++
    const current = reader.read()
    expect(list).toHaveBeenCalledTimes(2)
    old.resolve(reply('old-account'))
    await Promise.resolve()
    await Promise.resolve()
    expect(reader.read()).toBe(current)
    next.resolve(reply('current-account'))
    await expect(previous).resolves.toEqual(reply('current-account'))
    await expect(current).resolves.toEqual(reply('current-account'))
    expect(list).toHaveBeenCalledTimes(2)
  })

  it('checks generation at settlement even before the reset event arrives', async () => {
    const old = Promise.withResolvers<ReturnType<typeof reply>>()
    const list = vi.fn().mockReturnValueOnce(old.promise).mockResolvedValue(reply('new'))
    let generation: number | undefined = 1
    const reader = createRosterReader({ remote: { agentPresets: { list } } } as never, () => generation)
    const pending = reader.read()
    generation = undefined
    generation = 2
    old.resolve(reply('old'))
    await expect(pending).resolves.toEqual(reply('new'))
    expect(list).toHaveBeenCalledTimes(2)
  })

  it('discards stale failures and permits retries after a current failure', async () => {
    const old = Promise.withResolvers<ReturnType<typeof reply>>()
    const list = vi.fn().mockReturnValueOnce(old.promise).mockRejectedValueOnce(new Error('offline')).mockResolvedValue(reply('new'))
    const reader = createRosterReader({ remote: { agentPresets: { list } } } as never)
    const pending = reader.read()
    reader.invalidate()
    old.reject(new Error('old connection'))
    await expect(pending).resolves.toEqual({ ok: false, error: 'offline' })
    await expect(reader.read()).resolves.toEqual(reply('new'))
    expect(list).toHaveBeenCalledTimes(3)
  })

  it('does not share requests between plugin instances', async () => {
    const list = vi.fn().mockResolvedValue(reply('standard'))
    const ctx = { remote: { agentPresets: { list } } } as never
    await Promise.all([createRosterReader(ctx).read(), createRosterReader(ctx).read()])
    expect(list).toHaveBeenCalledTimes(2)
  })
})
