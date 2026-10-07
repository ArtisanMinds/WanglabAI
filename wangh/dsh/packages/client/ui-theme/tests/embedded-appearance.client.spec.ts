// @vitest-environment jsdom
import { Context } from '@deepseek-ai/cordis'
import { afterEach, expect, it, vi } from 'vitest'
import { stubConfigForm } from '@deepseek-ai/dsh-client-test-runtime'
import { ThemeRuntime } from '../src/client/index.ts'
import type { ThemeSettings } from '../src/theme-settings.ts'
import { installEmbeddedAppearance } from '../src/client/embedded-appearance.ts'

afterEach(() => { vi.unstubAllGlobals() })

it('requests and applies the embedding appearance throughout the owning lifetime', async () => {
  const parent = { postMessage: vi.fn() }
  vi.stubGlobal('__DSH_EMBEDDED__', true)
  vi.stubGlobal('parent', parent)
  const ctx = new Context()
  const host = stubConfigForm<ThemeSettings>()
  const theme = new ThemeRuntime(ctx, host.scope)
  installEmbeddedAppearance(ctx, theme)
  expect(parent.postMessage).toHaveBeenCalledWith({ type: 'wangh:dsh:preferences-request' }, window.location.origin)
  const deliver = (preference: string, highContrastMode = false): void => {
    window.dispatchEvent(new MessageEvent('message', {
      origin: window.location.origin,
      source: window.parent,
      data: { type: 'wangh:dsh:preferences', theme: preference, textScale: 1.2, highContrastMode },
    }))
  }
  deliver('oled-dark', true)
  expect(theme.getTheme().active.colorScheme).toBe('dark')
  expect(theme.getTheme().revision).toBeGreaterThan(0)
  expect(document.documentElement.style.getPropertyValue('--app-text-scale')).toBe('1.2')
  expect(document.documentElement.hasAttribute('data-wangh-oled')).toBe(true)
  expect(document.documentElement.hasAttribute('data-wangh-high-contrast')).toBe(true)
  deliver('light')
  expect(theme.getTheme().active.colorScheme).toBe('light')
  expect(document.documentElement.hasAttribute('data-wangh-oled')).toBe(false)
  expect(document.documentElement.hasAttribute('data-wangh-high-contrast')).toBe(false)
  expect(host.set).not.toHaveBeenCalled()
  deliver('light', true)
  await ctx.fiber.dispose()
  expect(document.documentElement.hasAttribute('data-wangh-high-contrast')).toBe(false)
  deliver('dark')
  expect(theme.getTheme().active.colorScheme).toBe('light')
  expect(document.documentElement.style.getPropertyValue('--app-text-scale')).toBe('')
})

it('publishes an embedded scale change even when the color preference is unchanged', async () => {
  const parent = { postMessage: vi.fn() }
  vi.stubGlobal('__DSH_EMBEDDED__', true)
  vi.stubGlobal('parent', parent)
  const ctx = new Context()
  const host = stubConfigForm<ThemeSettings>()
  const theme = new ThemeRuntime(ctx, host.scope)
  installEmbeddedAppearance(ctx, theme)
  const send = (textScale: number): void => { window.dispatchEvent(new MessageEvent('message', {
    origin: window.location.origin,
    source: window.parent,
    data: { type: 'wangh:dsh:preferences', theme: 'light', textScale },
  })) }
  send(1)
  const revision = theme.getTheme().revision
  send(1.25)
  expect(theme.getTheme().revision).toBeGreaterThan(revision)
  expect(document.documentElement.style.getPropertyValue('--app-text-scale')).toBe('1.25')
  await ctx.fiber.dispose()
})
