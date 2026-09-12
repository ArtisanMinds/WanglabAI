// @vitest-environment jsdom
import { afterEach, expect, it, vi } from 'vitest'
import { Context } from '@deepseek-ai/cordis'
import { stubSettingsScope } from '@deepseek-ai/dsh-client-test-runtime'
import { ThemeRuntime } from '../src/client/index.ts'
import { installEmbeddedAppearance } from '../src/client/embedded-appearance.ts'
import type { ThemeSettings } from '../src/theme-settings.ts'

const originalParent = Object.getOwnPropertyDescriptor(window, 'parent')!

afterEach(() => {
  vi.unstubAllGlobals()
  Object.defineProperty(window, 'parent', originalParent)
})

it('follows trusted host appearance updates without persisting or allowing late DSH settings to override them', async () => {
  vi.stubGlobal('__DSH_EMBEDDED__', true)
  const parent = { postMessage: vi.fn() }
  Object.defineProperty(window, 'parent', { configurable: true, value: parent })
  const host = stubSettingsScope<ThemeSettings>()
  const ctx = new Context()
  const theme = new ThemeRuntime(ctx, host.scope)
  installEmbeddedAppearance(ctx, theme)
  const root = document.documentElement
  const send = (theme: string, textScale: number, source: unknown = parent, origin = window.location.origin): void => {
    window.dispatchEvent(new MessageEvent('message', {
      source: source as MessageEventSource,
      origin,
      data: { type: 'wangh:dsh:preferences', theme, textScale },
    }))
  }

  expect(parent.postMessage).toHaveBeenCalledWith({ type: 'wangh:dsh:preferences-request' }, window.location.origin)
  send('dark', 1.25, window)
  send('dark', 1.25, parent, 'https://unrelated.example')
  send('invalid', 1.25)
  send('dark', Number.NaN)
  send('dark', 0)
  expect(theme.getTheme().preference).toBe('system')
  expect(root.style.getPropertyValue('--app-text-scale')).toBe('')

  send('oled-dark', 1.25)
  expect(theme.getTheme().active.colorScheme).toBe('dark')
  expect(root.hasAttribute('data-wangh-oled')).toBe(true)
  expect(root.style.getPropertyValue('--app-text-scale')).toBe('1.25')
  expect(host.set).not.toHaveBeenCalled()
  host.publish({ status: 'ready', value: { preference: 'light' }, revision: 1, writable: true })
  expect(theme.getTheme().preference).toBe('dark')

  send('light', 1.5)
  expect(theme.getTheme().active.colorScheme).toBe('light')
  expect(root.hasAttribute('data-wangh-oled')).toBe(false)
  expect(root.style.getPropertyValue('--app-text-scale')).toBe('1.5')
  expect(host.set).not.toHaveBeenCalled()

  window.dispatchEvent(new MessageEvent('message', {
    source: parent as unknown as MessageEventSource,
    origin: window.location.origin,
    data: { type: 'wangh:dsh:preferences', theme: 'light', textScale: 1, backgroundImageUrl: '/wallpaper.jpg' },
  }))
  expect(root.hasAttribute('data-wangh-background')).toBe(true)
  expect(root.style.getPropertyValue('--wangh-background-image')).toContain('/wallpaper.jpg')
  send('light', 1)
  expect(root.hasAttribute('data-wangh-background')).toBe(false)
  expect(root.style.getPropertyValue('--wangh-background-image')).toBe('')

  await ctx.fiber.dispose()
  expect(root.style.getPropertyValue('--app-text-scale')).toBe('')
  send('dark', 1)
  expect(theme.getTheme().preference).toBe('light')
  expect(root.style.getPropertyValue('--app-text-scale')).toBe('')
})
