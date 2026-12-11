// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen } from '@testing-library/react'
import { afterEach, describe, expect, it } from 'vitest'
import { MarkdownText } from './markdown-test-components.tsx'
import type { MarkdownPathImages } from '../src/client/markdown/MarkdownText.tsx'
import { markdownLabels } from './labels.client.ts'

afterEach(cleanup)

const LOCAL_IMAGE = '![diagram](/tmp/graph.png)'

/** Drop the per-mount load tag to compare against the resolver's URL. */
const resolverSrc = (image: Element | null | undefined): string | undefined =>
  image?.getAttribute('src')?.replace(/[?&]load=\d+$/u, '')

const mapping = (value: string): string | undefined =>
  value === '/tmp/graph.png' ? 'https://cdn.example.com/graph.png' : undefined

describe('MarkdownText local-path images', () => {
  it.each(['下载图片', 'Download image'])('localizes the owned image download action as %s', download => {
    const url = '/api/v1/files/image-a/content'
    render(<MarkdownText text={`![Generated](${url})\n\n[Download](${url}?attachment=true)`}
      labels={{ ...markdownLabels, download }} />)
    expect(screen.getByRole('link', { name: download }).getAttribute('href')).toBe(`${url}?attachment=true`)
    expect(screen.getByRole('img', { name: 'Generated' }).getAttribute('src')).toBe(url)
  })
  it.each([false, true])('renders owned file images and download links on the browser origin (streaming: %s)', streaming => {
    const url = '/api/v1/files/616b90ec-9453-41fa-b07b-8a4f18247b24/content'
    render(<MarkdownText text={`![Generated](${url})\n\n[Download](${url}?attachment=true)`} streaming={streaming} />)
    expect(screen.getByRole('img', { name: 'Generated' }).getAttribute('src')).toBe(url)
    expect(screen.getByRole('link', { name: 'Download' }).getAttribute('href')).toBe(`${url}?attachment=true`)
  })

  it.each(['/api/v1/files/../content', '/api/v1/files/id/content?redirect=https://example.com', '//example.com/api/v1/files/id/content'])('does not recognize other relative routes as owned files: %s', url => {
    const view = render(<MarkdownText text={`![Generated](${url})\n\n[Download](${url})`} />)
    expect(view.container.querySelector('img')).toBeNull()
    expect(screen.queryByRole('link')).toBeNull()
  })

  it('renders authored alt text when no path vocabulary exists', () => {
    const { container } = render(<MarkdownText text={LOCAL_IMAGE} />)
    expect(container.querySelector('img')).toBeNull()
    expect(screen.getByText('diagram')).toBeTruthy()
  })

  it('rewrites a local image path through the vocabulary', () => {
    const pathImages: MarkdownPathImages = { resolve: mapping }
    const { container } = render(<MarkdownText text={LOCAL_IMAGE} pathImages={pathImages} />)
    const image = container.querySelector('img')
    expect(resolverSrc(image)).toBe('https://cdn.example.com/graph.png')
    expect(image?.getAttribute('alt')).toBe('diagram')
  })

  it.each(['diagram', ''])('shows authored text after an image fails with alt %j', (alt) => {
    const pathImages: MarkdownPathImages = { resolve: mapping }
    const { container } = render(
      <MarkdownText text={`![${alt}](/tmp/graph.png)`} pathImages={pathImages} />,
    )
    fireEvent.error(screen.getByAltText(alt))
    expect(container.querySelector('img')).toBeNull()
    expect(container.textContent).toBe(alt || '/tmp/graph.png')
  })

  it('loads a replacement destination after the preceding image failed', () => {
    const pathImages: MarkdownPathImages = { resolve: value => `https://example.com${value}` }
    const { container, rerender } = render(
      <MarkdownText text={LOCAL_IMAGE} pathImages={pathImages} />,
    )
    fireEvent.error(screen.getByRole('img'))
    rerender(<MarkdownText text="![](/tmp/replacement.png)" pathImages={pathImages} />)
    expect(resolverSrc(container.querySelector('img')))
      .toBe('https://example.com/tmp/replacement.png')
  })

  it('keeps the alt fallback when the vocabulary misses', () => {
    const pathImages: MarkdownPathImages = { resolve: () => undefined }
    const { container } = render(<MarkdownText text={LOCAL_IMAGE} pathImages={pathImages} />)
    expect(container.querySelector('img')).toBeNull()
    expect(screen.getByText('diagram')).toBeTruthy()
  })

  it('accepts data and blob vocabulary results', () => {
    const data: MarkdownPathImages = { resolve: () => 'data:image/png;base64,AAAA' }
    const blob: MarkdownPathImages = { resolve: () => 'blob:https://example.com/id' }
    const dataRender = render(<MarkdownText text={LOCAL_IMAGE} pathImages={data} />)
    const blobRender = render(<MarkdownText text={LOCAL_IMAGE} pathImages={blob} />)
    expect(dataRender.container.querySelector('img')?.getAttribute('src'))
      .toBe('data:image/png;base64,AAAA')
    expect(blobRender.container.querySelector('img')?.getAttribute('src'))
      .toBe('blob:https://example.com/id')
  })

  it('rejects non-absolute vocabulary results', () => {
    for (const result of ['relative.png', '/api/image?path=%2Ftmp%2Fx.png', 'ftp://host/x.png']) {
      const pathImages: MarkdownPathImages = { resolve: () => result }
      const { container, unmount } = render(<MarkdownText text={LOCAL_IMAGE} pathImages={pathImages} />)
      expect(container.querySelector('img')).toBeNull()
      unmount()
    }
  })

  it('accepts only the Desktop file route from a local image resolver', () => {
    const src = 'dsh-app://app/api/file?path=%2Ftmp%2Fgraph.png'
    const view = render(<MarkdownText text={LOCAL_IMAGE} streaming pathImages={{ resolve: () => src }} />)
    expect(view.container.querySelector('img')).toBeNull()
    view.rerender(<MarkdownText text={LOCAL_IMAGE} pathImages={{ resolve: () => src }} />)
    expect(resolverSrc(view.getByRole('img'))).toBe(src)
    for (const result of ['dsh-app://shell/api/file?path=x', 'dsh-app://app/assets/image.png',
      'dsh-app://app/api/file-other?path=x', 'dsh-app://app.example/api/file?path=x']) {
      view.rerender(<MarkdownText text={LOCAL_IMAGE} pathImages={{ resolve: () => result }} />)
      expect(view.container.querySelector('img')).toBeNull()
    }
    view.rerender(<MarkdownText text={`![diagram](${src})`} />)
    expect(view.container.querySelector('img')).toBeNull()
  })

  it('gives each newly mounted image of one path its own source and keeps it across rerenders', () => {
    const pathImages: MarkdownPathImages = { resolve: () => 'https://example.com/api/file?path=%2Ftmp%2Fgraph.png' }
    const first = render(<MarkdownText text={LOCAL_IMAGE} pathImages={pathImages} />)
    const src = first.container.querySelector('img')?.getAttribute('src')
    expect(src).toMatch(/^https:\/\/example\.com\/api\/file\?path=%2Ftmp%2Fgraph\.png&load=\d+$/u)
    first.rerender(<MarkdownText text={LOCAL_IMAGE} pathImages={pathImages} />)
    expect(first.container.querySelector('img')?.getAttribute('src')).toBe(src)
    const second = render(<MarkdownText text={LOCAL_IMAGE} pathImages={pathImages} />)
    expect(second.container.querySelector('img')?.getAttribute('src')).not.toBe(src)
  })

  it('leaves remote images untouched even when the vocabulary maps them', () => {
    const remote = '![remote](https://example.com/a.png)'
    const pathImages: MarkdownPathImages = { resolve: () => 'https://cdn.example.com/b.png' }
    const { container } = render(<MarkdownText text={remote} pathImages={pathImages} />)
    expect(container.querySelector('img')?.getAttribute('src')).toBe('https://example.com/a.png')
  })

  it('rewrites reference-style local image destinations', () => {
    const reference = ['![diagram][fig]', '', '[fig]: /tmp/graph.png'].join('\n')
    const pathImages: MarkdownPathImages = { resolve: mapping }
    const { container } = render(<MarkdownText text={reference} pathImages={pathImages} />)
    expect(resolverSrc(container.querySelector('img')))
      .toBe('https://cdn.example.com/graph.png')
  })

  it('applies the vocabulary only to settled renders, never while streaming', () => {
    const pathImages: MarkdownPathImages = { resolve: mapping }
    const { container, rerender } = render(
      <MarkdownText text={LOCAL_IMAGE} streaming pathImages={pathImages} />,
    )
    // Streaming messages may still grow, so their prose keeps the inert alt
    // fallback until the settled pass self-heals it.
    expect(container.querySelector('img')).toBeNull()
    rerender(<MarkdownText text={LOCAL_IMAGE} pathImages={pathImages} />)
    expect(resolverSrc(container.querySelector('img')))
      .toBe('https://cdn.example.com/graph.png')
  })
})
