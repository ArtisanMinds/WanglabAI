// @vitest-environment jsdom
/** Retained embedded PTYs reuse the application palette without reconnecting. */
import { cleanup, render, waitFor } from '@testing-library/react'
import { afterEach, expect, it, vi } from 'vitest'
import type { ThemeSnapshot } from '@deepseek-ai/dsh-client-ui-theme/client'
import { EmbeddedTerminalPanel } from '../src/client/EmbeddedTerminalPanel.tsx'
import { makeTranslate } from '@deepseek-ai/dsh-client-test-runtime'
import { en } from '../src/client/locales.ts'

const fake = vi.hoisted(() => ({ options: {} as { theme?: { background?: string; foreground?: string; red?: string } },
  osc: new Map<number, (data: string) => boolean>(), disposed: vi.fn() }))
vi.mock('@xterm/xterm', () => ({ Terminal: class {
  options = fake.options
  parser = { registerOscHandler: (code: number, handler: (data: string) => boolean) => {
    fake.osc.set(code, handler); return { dispose: vi.fn() }
  } }
  loadAddon() {} open() {} focus() {} write() {} dispose = fake.disposed
  onData() { return { dispose: vi.fn() } } onBinary() { return { dispose: vi.fn() } }
} }))
vi.mock('@xterm/addon-fit', () => ({ FitAddon: class { fit() {} } }))
vi.mock('@xterm/addon-web-links', () => ({ WebLinksAddon: class {} }))
afterEach(() => { cleanup(); vi.restoreAllMocks(); fake.osc.clear(); delete fake.options.theme })

it('updates a mounted emulator on theme changes and preserves OSC colors and its lease', async () => {
  let dark = false
  vi.spyOn(window, 'getComputedStyle').mockImplementation(() => ({ getPropertyValue: (key: string) =>
    key === '--dsw-alias-bg-layer-1' ? dark ? '#111111' : '#ffffff' : dark ? '#eeeeee' : '#000000',
  }) as CSSStyleDeclaration)
  const createTerminal = vi.fn(async () => ({ lease: 'lease', wsPath: '/ws', closePath: '/close' }))
  const connectTerminal = vi.fn(() => ({ close: vi.fn() }) as never)
  const closeTerminal = vi.fn()
  const props = { id: 'tab', chatId: 'chat', slot: 0 as const, active: true, createTerminal, connectTerminal, closeTerminal, t: makeTranslate(en) }
  const view = render(<EmbeddedTerminalPanel {...props} theme={{ revision: 1 } as ThemeSnapshot} />)
  await waitFor(() => expect(connectTerminal).toHaveBeenCalledTimes(1))
  expect(fake.options.theme).toMatchObject({ background: '#ffffff', foreground: '#000000' })
  fake.osc.get(4)?.('1;#00ff00')
  dark = true
  view.rerender(<EmbeddedTerminalPanel {...props} theme={{ revision: 2 } as ThemeSnapshot} />)
  expect(fake.options.theme).toMatchObject({ background: '#111111', foreground: '#eeeeee', red: '#00ff00' })
  expect(createTerminal).toHaveBeenCalledTimes(1)
  expect(closeTerminal).not.toHaveBeenCalled()
})
