// @vitest-environment jsdom
import { cleanup, render } from '@testing-library/react'
import { afterEach, describe, expect, it } from 'vitest'
import { LinkIconMedium, LinkIconRegular, classifyLinkPath, type LinkIconKind } from '@deepseek-ai/dsh-client-ui-primitives/client'

afterEach(cleanup)

describe('classifyLinkPath', () => {
  it.each([
    ['src/render.tsx', 'typescript'], ['site.scss', 'css'], ['index.html', 'html'],
    ['export.CSV', 'spreadsheet'], ['export.tsv', 'spreadsheet'], ['hero.png', 'image'],
    ['report.xlsm', 'spreadsheet'], ['report.xlsb', 'spreadsheet'], ['template.xltx', 'spreadsheet'],
    ['sheet.ods', 'spreadsheet'], ['template.ots', 'spreadsheet'], ['budget.numbers', 'spreadsheet'],
    ['deck.key', 'presentation'], ['letter.rtf', 'word'], ['letter.odt', 'word'], ['letter.pages', 'word'],
    ['report.pdf', 'pdf'], ['budget.xlsx', 'spreadsheet'], ['deck.pptx', 'presentation'],
    ['notes.md', 'markdown'], ['clip.mp4', 'video'], ['notes.unknownext', 'document'],
    ['Makefile', 'document'], ['README', 'document'], ['C:\\work\\summary.docx', 'word'],
    ['archive.tar/.hidden', 'document'],
  ] as [string, LinkIconKind][])('%s → %s', (path, kind) => { expect(classifyLinkPath(path)).toBe(kind) })
})

describe('LinkIcon', () => {
  const kinds: LinkIconKind[] = ['url', 'folder', 'code', 'image', 'document', 'pdf', 'word', 'spreadsheet', 'presentation']
  it.each(kinds)('%s uses bundled accessible artwork', kind => {
    const svg = render(<LinkIconRegular kind={kind} />).container.querySelector('svg')!
    expect(svg.getAttribute('aria-hidden')).toBe('true')
    if (kind === 'url') expect(svg.querySelector('use')?.getAttribute('href')).toBe('#dsw-icon-globe-outline-regular')
    else expect(svg.querySelector('path')).not.toBeNull()
    expect(svg.querySelectorAll('image, script, foreignObject')).toHaveLength(0)
  })
  it('keeps the same file artwork in regular and medium seats', () => {
    for (const kind of kinds.filter(kind => kind !== 'url')) {
      expect(render(<LinkIconRegular kind={kind} />).container.innerHTML).toBe(render(<LinkIconMedium kind={kind} />).container.innerHTML)
    }
  })
  it('defaults to 14px and forwards the requested size and class', () => {
    expect(render(<LinkIconRegular kind="url" />).container.querySelector('svg')!.getAttribute('width')).toBe('14')
    const svg = render(<LinkIconMedium kind="folder" size={20} className="x" />).container.querySelector('svg')!
    expect(svg.getAttribute('width')).toBe('20'); expect(svg.getAttribute('height')).toBe('20')
    expect(svg.classList.contains('x')).toBe(true)
  })
})

/** One host per mapped site, plus aliases that must resolve to a mark already listed. */
const SITE_URLS: string[] = [
  'https://github.com/org/repo',
  'https://gist.github.com/abc',
  'https://org.github.io/repo',
  'https://raw.githubusercontent.com/org/repo/main/a.ts',
  'https://gitlab.com/org/repo',
  'https://www.npmjs.com/package/x',
  'https://pypi.org/project/x',
  'https://stackoverflow.com/q/1',
  'https://developer.mozilla.org/en-US/docs/Web',
  'https://en.wikipedia.org/wiki/Harness',
  'https://news.ycombinator.com/item?id=1',
  'https://youtu.be/dQw4w9WgXcQ',
  'https://x.com/x',
  'https://www.bilibili.com/video/BV1',
  'https://zhuanlan.zhihu.com/p/1',
  'https://juejin.cn/post/1',
  'https://blog.csdn.net/post/1',
  'https://www.google.com/search?q=1',
  'https://baike.baidu.com/item/1',
  'https://duckduckgo.com/?q=1',
  'https://www.tiktok.com/@x',
  'https://www.netflix.com/title/1',
  'https://open.spotify.com/track/1',
  'https://www.facebook.com/x',
  'https://www.instagram.com/x',
  'https://www.reddit.com/r/x',
  'https://t.me/x',
  'https://weixin.qq.com/x',
  'https://im.qq.com/x',
  'https://wa.me/1',
  'https://weibo.com/x',
  'https://item.taobao.com/item.htm?id=1',
  'https://www.aliexpress.com/item/1',
  'https://www.ebay.com/itm/1',
  'https://www.quora.com/q/1',
  'https://www.v2ex.com/t/1',
  'https://www.apple.com/mac',
]

/** Bundled SVG geometry of the mark a URL renders. */
function glyphPath(href: string): string {
  const { container } = render(<LinkIconMedium kind="url" href={href} />)
  return container.querySelector('svg')!.innerHTML
}

describe('LinkIcon site marks', () => {
  it('draws each mapped site its own mark, not the globe', () => {
    const globe = render(<LinkIconMedium kind="url" />).container.querySelector('svg')!.innerHTML
    const marks = SITE_URLS.map(glyphPath)
    expect(marks).not.toContain(globe)
    // Thirty-seven destinations, thirty-four mapped sites: the three extra
    // GitHub hosts share the GitHub mark, and any other number means the site
    // list grew without this expectation moving with it.
    expect(new Set(marks).size).toBe(34)
  })

  it('resolves the aliases of one site to the same mark', () => {
    const github = glyphPath('https://github.com/org/repo')
    expect(glyphPath('https://gist.github.com/abc')).toBe(github)
    expect(glyphPath('https://org.github.io/repo')).toBe(github)
    expect(glyphPath('https://raw.githubusercontent.com/org/repo/main/a.ts')).toBe(github)
    expect(glyphPath('https://www.npmjs.com/package/x')).toBe(glyphPath('https://npmjs.com/package/x'))
    expect(glyphPath('https://en.wikipedia.org/wiki/Harness')).toBe(glyphPath('https://www.wikipedia.org'))
    expect(glyphPath('https://youtu.be/dQw4w9WgXcQ')).toBe(glyphPath('https://m.youtube.com/watch?v=1'))
    expect(glyphPath('https://twitter.com/x')).toBe(glyphPath('https://x.com/x'))
    expect(glyphPath('https://telegram.org/x')).toBe(glyphPath('https://t.me/x'))
    expect(glyphPath('https://whatsapp.com/x')).toBe(glyphPath('https://wa.me/1'))
  })

  it('keeps the longer suffix mark for a subdomain of a mapped host', () => {
    // weixin.qq.com ends in qq.com as well, so the longest match has to win.
    expect(glyphPath('https://weixin.qq.com/x')).not.toBe(glyphPath('https://im.qq.com/x'))
  })

  it.each([
    ['no destination', undefined],
    ['an unknown host', 'https://example.com/a'],
    ['a host that only ends in a mapped name', 'https://notgithub.com/a'],
    ['a non-http scheme', 'mailto:owner@example.com'],
    ['a destination that is not a URL', 'src/index.ts'],
    ['a single-label host', 'https:///a'],
  ])('keeps the globe for %s', (_case, href) => {
    const globe = render(<LinkIconMedium kind="url" />).container.querySelector('svg')!.outerHTML
    expect(render(<LinkIconMedium kind="url" href={href} />).container.querySelector('svg')!.outerHTML).toBe(globe)
  })

  it('ignores the destination for file categories', () => {
    const plain = render(<LinkIconMedium kind="code" />).container.querySelector('svg')!.outerHTML
    expect(render(<LinkIconMedium kind="code" href="https://github.com/a" />).container.querySelector('svg')!.outerHTML).toBe(plain)
  })

  it('sizes the site mark through the shared seat', () => {
    const { container } = render(<LinkIconMedium kind="url" href="https://github.com/a" size={20} className="x" />)
    const svg = container.querySelector('svg')!
    expect(svg.getAttribute('width')).toBe('20')
    expect(svg.getAttribute('height')).toBe('20')
    expect(svg.classList.contains('x')).toBe(true)
    expect(svg.getAttribute('aria-hidden')).toBe('true')
    expect(container.innerHTML).toContain('currentColor')
    expect(container.innerHTML).not.toMatch(/#[0-9a-fA-F]{3,8}"/)
  })
})
