// @vitest-environment jsdom
import { cleanup, render } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { MarkdownText } from '@deepseek-ai/dsh-client-ui-primitives'
import { copyAssistantSelection } from '../src/client/message-copy.ts'
import { domToClipboardHtml, domToMarkdown } from '../src/client/message-copy-markdown.ts'

afterEach(() => { cleanup(); document.getSelection()?.removeAllRanges() })

describe('assistant Markdown copy', () => {
  it('preserves Markdown, formula source and clickable local files without toolbar labels', () => {
    const view = render(<MarkdownText text={'**Strong** and [docs](https://example.com)\n\n$x^2$\n\n[Report](report.md)\n\n`report.md`\n\n```math\nx=1\n```\n\n```js\nconst x = 1\n```'}
      fileMentions={{ resolve: value => value === 'report.md' ? { title: value, label: value, open: () => {} } : undefined }} />)
    const markdown = domToMarkdown(view.container)
    expect(markdown).toContain('**Strong**')
    expect(markdown).toContain('[docs](https://example.com)')
    expect(markdown).toContain('$x^2$')
    expect(markdown).toContain('[Report](report.md)')
    expect(markdown).toContain('`report.md`')
    expect(markdown).toContain('$$\nx=1\n$$')
    expect(markdown).toContain('```js\nconst x = 1\n```')
    expect(markdown).not.toContain('复制')
    expect(markdown).not.toContain('自动换行')
  })

  it('keeps preview-button images when copying a whole response', () => {
    const view = render(<MarkdownText text="![Plot](/api/v1/files/image/content)"
      mediaActions={{ openImage: () => {}, downloadLabel: '下载', previewLabel: '预览' }} />)
    expect(domToMarkdown(view.container)).toContain('![Plot](/api/v1/files/image/content)')
  })

  it('copies a selection inside math as one formula using its outer source', () => {
    const view = render(<div data-chat-flow-kind="assistant-step"><MarkdownText text="The value is $x^2$." /></div>)
    const math = view.container.querySelector('.katex-html .mord')!
    const selection = document.getSelection()!
    const range = document.createRange()
    range.selectNodeContents(math)
    selection.addRange(range)
    const setData = vi.fn()
    const preventDefault = vi.fn()
    copyAssistantSelection({ target: math, clipboardData: { setData }, preventDefault, defaultPrevented: false } as unknown as ClipboardEvent)
    expect(setData).toHaveBeenCalledWith('text/plain', '$x^2$')
    expect(setData).toHaveBeenCalledWith('text/html', expect.stringContaining('<math xmlns="http://www.w3.org/1998/Math/MathML"'))
    expect(preventDefault).toHaveBeenCalledOnce()
  })

  it.each([
    String.raw`\|r(x)\|_2^2`,
    String.raw`\left\|e_{k+1}\right\|`,
    String.raw`\Big\|\sum_i r_i\nabla^2 r_i\Big\|`,
    String.raw`\lVert x\rVert`,
  ])('copies norm delimiters upright without changing a parallel relation: %s', (norm) => {
    const source = `$$\n${norm} + ${String.raw`a\parallel b`}\n$$`
    const { container } = render(<MarkdownText text={source} />)
    const html = domToClipboardHtml(container)
    const document = new DOMParser().parseFromString(html, 'text/html')
    const math = document.querySelector('math')!
    expect(math.getAttribute('display')).toBe('block')
    expect(math.namespaceURI).toBe('http://www.w3.org/1998/Math/MathML')
    expect(math.querySelector('annotation')?.textContent).toContain(norm)
    const symbols = Array.from(math.querySelectorAll('mi, mo'), node => node.textContent)
    expect(symbols.filter(symbol => symbol === '\u2016')).toHaveLength(2)
    expect(symbols.filter(symbol => symbol === '\u2225')).toHaveLength(1)
    expect(document.querySelector('.katex, .katex-html, [aria-hidden], [data-math-source]')).toBeNull()
    expect(domToMarkdown(container)).toBe(source)
  })

  it('keeps rich formatting, file links and preview images without buttons or theme colors', () => {
    const { container } = render(<MarkdownText
      text={'**Result** [Report](report.md)\n\n![Plot](/api/v1/files/plot/content)\n\n```js\nconst n = 2\n```'}
      fileMentions={{ resolve: value => value === 'report.md' ? { title: value, label: value, open: () => {} } : undefined }}
      mediaActions={{ openImage: () => {}, downloadLabel: 'Download', previewLabel: 'Preview' }}
    />)
    const document = new DOMParser().parseFromString(domToClipboardHtml(container), 'text/html')
    expect(document.querySelector('strong')?.textContent).toBe('Result')
    expect(document.querySelector('a')?.getAttribute('href')).toBe('report.md')
    expect(document.querySelector('img')?.getAttribute('src')).toBe('/api/v1/files/plot/content')
    expect(document.querySelector('pre')?.textContent).toContain('const n = 2')
    expect(document.querySelector('button, [style], [class], svg')).toBeNull()
  })

  it('copies selected source code verbatim without rich formula conversion', () => {
    const source = String.raw`const formula = "\|x\|"`
    const view = render(<div data-chat-flow-kind="assistant-step"><MarkdownText text={`\`\`\`js\n${source}\n\`\`\``} /></div>)
    const code = view.container.querySelector('code')!
    const range = document.createRange()
    range.selectNodeContents(code)
    document.getSelection()!.addRange(range)
    const setData = vi.fn()
    copyAssistantSelection({ target: code, clipboardData: { setData }, preventDefault: vi.fn(), defaultPrevented: false } as unknown as ClipboardEvent)
    expect(setData).toHaveBeenCalledWith('text/plain', source)
    expect(setData.mock.calls.some(([type]) => type === 'text/html')).toBe(false)
  })

  it('leaves selections spanning different messages to the browser', () => {
    const view = render(<><div data-chat-flow-kind="assistant-step">First</div><div data-chat-flow-kind="assistant-step">Second</div></>)
    const first = view.container.firstChild!
    const last = view.container.lastChild!
    const range = document.createRange()
    range.setStart(first.firstChild!, 0)
    range.setEnd(last.firstChild!, 6)
    document.getSelection()!.addRange(range)
    const setData = vi.fn()
    copyAssistantSelection({ target: first, clipboardData: { setData }, preventDefault: vi.fn(), defaultPrevented: false } as unknown as ClipboardEvent)
    expect(setData).not.toHaveBeenCalled()
  })
})
