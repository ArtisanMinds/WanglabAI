// @vitest-environment jsdom
import { cleanup, fireEvent, render, waitFor } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { MarkdownText, clipboardHtml as domToClipboardHtml } from '@deepseek-ai/dsh-client-ui-primitives'
import { assistantClipboardHtml, copyAssistantSelection } from '../src/client/message-copy.ts'
import { domToMarkdown } from '../src/client/message-copy-markdown.ts'
import { MessageIconActions } from '../src/client/chat/MessageIconActions.tsx'
import { makeTranslate } from '@deepseek-ai/dsh-client-test-runtime'
import { en as commonEn } from '@deepseek-ai/dsh-client-locale/src/locales/en.ts'
import { en } from '../src/client/locales.ts'

afterEach(() => { cleanup(); document.getSelection()?.removeAllRanges(); vi.unstubAllGlobals() })

function readBlob(blob: Blob): Promise<string> {
  return new Promise((resolve, reject) => {
    const reader = new FileReader()
    reader.onload = () => { resolve(String(reader.result)) }
    reader.onerror = () => { reject(reader.error) }
    reader.readAsText(blob)
  })
}

describe('assistant Markdown copy', () => {
  it('copies the same semantic Gauss–Newton equations through the full-message action and selection', async () => {
    const source = String.raw`**Gauss–Newton**

$$
\Delta x = -(J^{\mathsf T}J)^{-1}J^{\mathsf T}r,\quad
\frac{\|r(x)\|_2^2}{2},\quad
J=\begin{bmatrix}1&2\\3&4\end{bmatrix}
$$`
    const payloads: Record<string, Blob>[] = []
    vi.stubGlobal('ClipboardItem', class {
      constructor(data: Record<string, Blob>) { payloads.push(data) }
    })
    const write = vi.fn().mockResolvedValue(undefined)
    const writeText = vi.fn()
    vi.stubGlobal('navigator', { clipboard: { write, writeText } })
    const view = render(<>
      <div data-chat-flow=""><div data-assistant-seq="5"><div data-assistant-text="">Unrelated conversation</div></div></div>
      <div data-chat-flow="">
        <div data-chat-flow-kind="assistant-step" data-assistant-seq="5">
          <div data-assistant-text=""><MarkdownText text={source} /></div>
          <div data-reasoning-markdown="">Do not copy hidden process content.</div>
        </div>
        <MessageIconActions text={source} copyHtml={anchor => assistantClipboardHtml(anchor, 5)}
          clock="end" t={makeTranslate(en, commonEn)} />
      </div>
    </>)
    fireEvent.click(view.getByRole('button', { name: 'Copy' }))
    await waitFor(() => expect(view.getByRole('button', { name: 'Copied' })).toBeTruthy())
    expect(write).toHaveBeenCalledOnce()
    expect(writeText).not.toHaveBeenCalled()
    expect(await readBlob(payloads[0]!['text/plain']!)).toBe(source)
    const html = await readBlob(payloads[0]!['text/html']!)
    const doc = new DOMParser().parseFromString(html, 'text/html')
    expect(doc.querySelectorAll('math')).toHaveLength(1)
    expect(doc.querySelector('mfrac')).not.toBeNull()
    expect(doc.querySelectorAll('mtable mtr')).toHaveLength(2)
    expect(doc.querySelector('math')?.getAttribute('style')).toContain('Cambria Math')
    expect(doc.querySelector('annotation')?.textContent).toContain(String.raw`\|r(x)\|_2^2`)
    expect(html).not.toContain('Unrelated conversation')
    expect(html).not.toContain('hidden process')
    expect(doc.querySelector('button, .katex-html, svg')).toBeNull()

    const message = view.container.querySelector('[data-chat-flow-kind="assistant-step"]')!
    const body = message.querySelector('[data-assistant-text]')!
    const range = document.createRange()
    range.selectNodeContents(body)
    document.getSelection()!.addRange(range)
    const setData = vi.fn()
    copyAssistantSelection({ target: body, clipboardData: { setData }, preventDefault: vi.fn(), defaultPrevented: false } as unknown as ClipboardEvent)
    const selected = setData.mock.calls.find(([type]) => type === 'text/html')![1] as string
    const selectedMath = new DOMParser().parseFromString(selected, 'text/html').querySelector('math')
    expect(selectedMath?.outerHTML).toBe(doc.querySelector('math')?.outerHTML)
  })

  it('copies visible reasoning only when the provider returned no answer text', () => {
    const view = render(<div data-chat-flow=""><div data-assistant-seq="8">
      <div data-reasoning-markdown=""><MarkdownText text="Only available explanation $x^2$" /></div>
    </div><button type="button">Copy</button></div>)
    expect(assistantClipboardHtml(view.getByRole('button'), 8)).toContain('Only available explanation')
    expect(assistantClipboardHtml(view.getByRole('button'), 999)).toBeUndefined()
  })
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
