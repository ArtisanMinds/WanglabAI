// @vitest-environment jsdom
import { cleanup, render } from '@testing-library/react'
import { afterEach, describe, expect, it } from 'vitest'
import { LinkIcon, classifyLinkPath, type LinkIconKind } from '@deepseek-ai/dsh-client-ui-primitives'

afterEach(cleanup)

describe('classifyLinkPath', () => {
  it.each([
    ['src/markdown/render.tsx', 'typescript'],
    ['site/index.html', 'html'],
    ['data/export.CSV', 'spreadsheet'],
    ['shots/hero.png', 'image'],
    ['report.pdf', 'pdf'],
    ['deck.pptx', 'presentation'],
    ['notes.unknownext', 'document'],
    ['Makefile', 'document'],
    ['C:\\work\\summary.docx', 'word'],
    ['archive.tar/.hidden', 'document'],
  ] as [string, LinkIconKind][])('%s → %s', (path, kind) => {
    expect(classifyLinkPath(path)).toBe(kind)
  })
})

describe('LinkIcon', () => {
  const kinds: LinkIconKind[] = ['url', 'folder', 'code', 'image', 'document', 'pdf', 'word', 'presentation', 'spreadsheet']

  it.each(kinds)('%s renders an embedded decorative SVG without remote assets', (kind) => {
    const { container } = render(<LinkIcon kind={kind} />)
    const svg = container.querySelector('svg')!
    expect(svg).not.toBeNull()
    expect(svg.getAttribute('aria-hidden')).toBe('true')
    expect(svg.querySelector('path')).not.toBeNull()
    expect(svg.querySelector('image, use')).toBeNull()
  })

  it('every kind draws its own glyph', () => {
    const paths = kinds.map((kind) => {
      const { container } = render(<LinkIcon kind={kind} />)
      return container.querySelector('svg')!.innerHTML
    })
    expect(new Set(paths).size).toBe(kinds.length)
  })

  it('defaults to the 14px inline link seat; size and className land on the svg', () => {
    const { container } = render(<LinkIcon kind="url" />)
    expect(container.querySelector('svg')!.getAttribute('width')).toBe('14')
    const sized = render(<LinkIcon kind="folder" size={20} className="x" />)
    const svg = sized.container.querySelector('svg')!
    expect(svg.getAttribute('width')).toBe('20')
    expect(svg.getAttribute('height')).toBe('20')
    expect(svg.classList.contains('x')).toBe(true)
  })
})
