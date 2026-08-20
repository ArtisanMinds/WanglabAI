// @vitest-environment jsdom
import { cleanup, fireEvent, render } from '@testing-library/react'
import { afterEach, describe, expect, it } from 'vitest'
import * as primitives from '@deepseek-ai/dsh-client-ui-primitives'
import {
  IconApiOutline14, IconArchiveOutline20, IconFolderClose16, IconGoalOutline16, IconSendOutline16,
} from '@deepseek-ai/dsh-client-ui-primitives'

afterEach(() => {
  cleanup()
  const dshWindow = window as Window & {
    __DSH_EMBEDDED__?: unknown
    __DSH_SESSION_ID__?: unknown
    __DSH_MODEL_ICON_URL__?: unknown
    __DSH_MODEL_ICON_URLS__?: unknown
    __DSH_MODEL_IDENTITY__?: unknown
  }
  delete dshWindow.__DSH_EMBEDDED__
  delete dshWindow.__DSH_SESSION_ID__
  delete dshWindow.__DSH_MODEL_ICON_URL__
  delete dshWindow.__DSH_MODEL_ICON_URLS__
  delete dshWindow.__DSH_MODEL_IDENTITY__
})

// Icon components all share the IconProps signature; the barrel also exports
// non-icon atoms (different props shapes), so filter by prefix BEFORE typing.
const icons = Object.fromEntries(
  Object.entries(primitives).filter(([name]) => name.startsWith('Icon')),
) as Record<string, (p: primitives.IconProps) => React.JSX.Element>
const iconNames = Object.keys(icons)

describe('ic_ds_ icon set', () => {
  it('exports the full icon set (46 deepsuite + 20 figma extracts + four product glyphs outside those sets)', () => {
    expect(iconNames.length).toBe(70)
  })

  it.each(iconNames)('%s renders an svg with currentColor fills and no hardcoded palette', (name) => {
    const Icon = icons[name]!
    const { container } = render(<Icon />)
    const svg = container.querySelector('svg')
    expect(svg).not.toBeNull()
    const markup = container.innerHTML
    expect(markup).not.toMatch(/#[0-9a-fA-F]{3,8}"/)
    expect(markup).toContain('currentColor')
  })

  it('size and className props land on the root svg', () => {
    const { container } = render(<IconSendOutline16 size={20} className="x" />)
    const svg = container.querySelector('svg')!
    expect(svg.getAttribute('width')).toBe('20')
    expect(svg.getAttribute('height')).toBe('20')
    expect(svg.classList.contains('x')).toBe(true)
  })

  it('each glyph defaults to its own drawn size, not one set-wide default', () => {
    const api = render(<IconApiOutline14 />)
    expect(api.container.querySelector('svg')!.getAttribute('width')).toBe('14')
    const folder = render(<IconFolderClose16 />)
    expect(folder.container.querySelector('svg')!.getAttribute('width')).toBe('16')
    const archive = render(<IconArchiveOutline20 />)
    expect(archive.container.querySelector('svg')!.getAttribute('width')).toBe('20')
  })

  it('renders reusable goal glyphs without document-global ids', () => {
    const { container } = render(<><IconGoalOutline16 /><IconGoalOutline16 /></>)
    expect(container.querySelector('[id]')).toBeNull()
    expect(container.querySelector('[clip-path]')).toBeNull()
  })
})

describe('FishLogo', () => {
  it('renders the fish path in currentColor at the native ratio', () => {
    const { container } = render(<primitives.FishLogo />)
    const svg = container.querySelector('svg')!
    expect(svg.getAttribute('width')).toBe('24')
    expect(Number(svg.getAttribute('height'))).toBeCloseTo(17.66, 1)
    expect(svg.getAttribute('viewBox')).toBe('0 0 23.16 17.04')
    expect(container.querySelectorAll('path')).toHaveLength(1)
    expect(container.innerHTML).toContain('currentColor')
    expect(container.innerHTML).not.toContain('M0 0L23.16')
  })
})

describe('BrandWordmark', () => {
  it('can render the name artwork with or without its leading mark', () => {
    const view = render(<primitives.BrandWordmark />)
    expect(view.container.querySelector('[data-wangh-wordmark]')).not.toBeNull()
    expect(view.container.querySelector('[data-wangh-mark]')).not.toBeNull()
    expect(view.getByText('WangH')).toBeTruthy()

    view.rerender(<primitives.BrandWordmark includeMark={false} />)
    expect(view.container.querySelector('[data-wangh-mark]')).toBeNull()
    expect(view.getByText('WangH')).toBeTruthy()
  })
})

describe('WangH mark', () => {
  it('keeps a neutral mark without an embedded model bootstrap', () => {
    const { container } = render(<primitives.WangHMark />)
    const mark = container.querySelector('[data-wangh-mark]')!
    expect(mark.getAttribute('data-model-icon-state')).toBe('fallback')
    expect(mark.querySelector('img')).toBeNull()
  })

  it('loads only a scoped same-origin model icon and falls back on failure', () => {
    const dshWindow = window as Window & {
      __DSH_EMBEDDED__?: unknown
      __DSH_SESSION_ID__?: unknown
      __DSH_MODEL_ICON_URL__?: unknown
    }
    dshWindow.__DSH_EMBEDDED__ = true
    dshWindow.__DSH_SESSION_ID__ = 'chat-a'
    dshWindow.__DSH_MODEL_ICON_URL__ = '/api/v1/models/model/profile/image?id=model-a'

    const { container } = render(<primitives.WangHMark alt="Current model avatar" />)
    const mark = container.querySelector('[data-wangh-mark]')!
    const image = mark.querySelector('img')!
    expect(mark.getAttribute('data-model-icon-state')).toBe('loading')
    expect(mark.querySelector('[class*="fallback"]')).toBeNull()
    expect(image.src).toContain('/api/v1/models/model/profile/image?id=model-a')
    fireEvent.load(image)
    expect(mark.getAttribute('data-model-icon-state')).toBe('loaded')
    fireEvent.error(mark.querySelector('img')!)
    expect(mark.getAttribute('data-model-icon-state')).toBe('fallback')
    expect(mark.querySelector('img')).toBeNull()
  })

  it('resolves an exact historical model and never substitutes the current model icon', () => {
    const dshWindow = window as Window & {
      __DSH_EMBEDDED__?: unknown
      __DSH_SESSION_ID__?: unknown
      __DSH_MODEL_ICON_URL__?: unknown
      __DSH_MODEL_ICON_URLS__?: unknown
    }
    dshWindow.__DSH_EMBEDDED__ = true
    dshWindow.__DSH_SESSION_ID__ = 'chat-a'
    dshWindow.__DSH_MODEL_ICON_URL__ = '/api/v1/models/model/profile/image?id=current'
    dshWindow.__DSH_MODEL_ICON_URLS__ = {
      '["provider-a","model-a"]': '/api/v1/models/model/profile/image?id=model-a',
    }

    const exact = render(<primitives.WangHMark provider="provider-a" model="model-a" />)
    expect(exact.container.querySelector('img')?.getAttribute('src')).toContain('id=model-a')
    exact.unmount()

    const missing = render(<primitives.WangHMark provider="provider-b" model="model-b" />)
    expect(missing.container.querySelector('[data-model-provider]')?.getAttribute('data-model-provider'))
      .toBe('provider-b')
    expect(missing.container.querySelector('img')).toBeNull()
  })

  it.each(['https://example.invalid/model.png', '/api/v1/users/other/profile/image'])
    ('rejects an unscoped or non-model URL (%s)', (url) => {
      const dshWindow = window as Window & {
        __DSH_EMBEDDED__?: unknown
        __DSH_SESSION_ID__?: unknown
        __DSH_MODEL_ICON_URL__?: unknown
      }
      dshWindow.__DSH_EMBEDDED__ = true
      dshWindow.__DSH_SESSION_ID__ = 'chat-a'
      dshWindow.__DSH_MODEL_ICON_URL__ = url
      const { container } = render(<primitives.WangHMark />)
      const mark = container.querySelector('[data-wangh-mark]')!
      expect(mark.getAttribute('data-model-icon-state')).toBe('fallback')
      expect(mark.querySelector('img')).toBeNull()
    })
})
