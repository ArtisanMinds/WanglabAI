// @vitest-environment jsdom
/** Accumulated document rendering through the real streaming CodeBlock. */
import { readFileSync } from 'node:fs'
import { dirname, resolve } from 'node:path'
import { fileURLToPath } from 'node:url'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { cleanup, fireEvent, render, waitFor } from '@testing-library/react'
import type { SessionId } from '@deepseek-ai/dsh-session/types'
import { absoluteFileAddress, sessionFileAddress } from '@deepseek-ai/dsh-util-workspace-path'
import { CodeBody } from '../src/client/code/CodeBody.tsx'
import { TextBody } from '../src/client/text/TextBody.tsx'
import type { CodeBodyProps } from '../src/client/code/CodeBody.tsx'
import type { DocumentContent } from '../src/client/document/contract.ts'
import { en, zh } from '../src/client/code/locales.ts'
import css from '../src/client/code/CodeBody.module.css'
import primitiveCss from '../../ui-primitives/src/client/markdown/CodeBlock.module.css'

const SESSION = 'code-preview' as SessionId
let stylesheet: HTMLStyleElement | undefined

afterEach(() => {
  try {
    cleanup()
  } finally {
    stylesheet?.remove()
    stylesheet = undefined
  }
})

function contents(pages: readonly string[], eof = false): DocumentContent {
  let offset = 1
  return {
    kind: 'text', text: pages.join('\n'), eof,
    pages: pages.map((text) => {
      const page = { offset, text, lines: text.split('\n').length }
      offset += page.lines
      return page
    }),
  }
}

/** Unused framework seats are omitted; this renderer reads only owner data and t. */
function props(content: DocumentContent, overrides: Partial<CodeBodyProps> = {}): CodeBodyProps {
  return {
    resourceAddress: sessionFileAddress(SESSION, 'source.ts'), sessionId: SESSION,
    content, wrap: false, t: (key: keyof typeof en) => en[key], ...overrides,
  } as CodeBodyProps
}

function element(root: HTMLElement, selector: string): HTMLElement {
  const found = root.querySelector<HTMLElement>(selector)
  if (found === null) throw new Error(`missing ${selector}`)
  return found
}

function tokens(root: HTMLElement) {
  return [...root.querySelectorAll('.shiki .line')].map(line =>
    [...line.querySelectorAll<HTMLElement>('span[style]')].map(span => [span.textContent, span.style.color]))
}

/** Apply both source stylesheets using Vite's module names; jsdom has no CSS loader. */
function installStyles(): void {
  const directory = dirname(fileURLToPath(import.meta.url))
  const own = readFileSync(resolve(directory, '../src/client/code/CodeBody.module.css'), 'utf8')
    .replaceAll('.renderer', `.${css.renderer}`).replaceAll('.code', `.${css.code}`)
  const shared = readFileSync(resolve(directory, '../../ui-primitives/src/client/markdown/CodeBlock.module.css'), 'utf8')
    .replaceAll('.block', `.${primitiveCss.block}`)
    .replaceAll('.content', `.${primitiveCss.content}`)
  stylesheet = document.createElement('style')
  // The shared defaults load last to prove the renderer's selectors override them.
  stylesheet.textContent = `${own}\n${shared}`
  document.head.append(stylesheet)
}

describe('CodeBody', () => {
  it.each(['notes.txt', 'README', 'script.py'])('saves %s through the plain-text renderer with the shared editor', async path => {
    const saveFile = vi.fn(async () => {}), reload = vi.fn()
    const value = props(contents(['original\n'], true), {
      resourceAddress: sessionFileAddress(SESSION, path), saveFile, reload,
      useTabInfo: () => ({ tab: { navigation: { revision: 0 } } }) as ReturnType<CodeBodyProps['useTabInfo']>,
    })
    const view = render(<TextBody {...value} sourceT={value.t} />)
    if (path === 'notes.txt') fireEvent.doubleClick(element(view.container, 'pre'))
    else fireEvent.click(view.getByRole('button', { name: en.edit }))
    fireEvent.change(view.getByRole('textbox'), { target: { value: 'changed\n' } })
    fireEvent.keyDown(view.getByRole('textbox'), { key: 's', ctrlKey: true })
    await waitFor(() => { expect(saveFile).toHaveBeenCalledWith(path, 'changed\n', 'original\n') })
    expect(reload).toHaveBeenCalledOnce()
  })

  it('keeps the draft after a failed write and permits saving it again', async () => {
    const saveFile = vi.fn().mockRejectedValueOnce(new Error('Write failed')).mockResolvedValueOnce(undefined)
    const view = render(<CodeBody {...props(contents(['original\n'], true), { saveFile })} />)
    fireEvent.click(view.getByRole('button', { name: en.edit }))
    fireEvent.change(view.getByRole('textbox'), { target: { value: 'changed\n' } })
    fireEvent.click(view.getByRole('button', { name: en.save }))
    await waitFor(() => { expect(view.getByText('Write failed')).toBeTruthy() })
    expect((view.getByRole('textbox') as HTMLTextAreaElement).value).toBe('changed\n')
    fireEvent.click(view.getByRole('button', { name: en.save }))
    await waitFor(() => { expect(view.queryByRole('textbox')).toBeNull() })
    expect(saveFile).toHaveBeenLastCalledWith('source.ts', 'changed\n', 'original\n')
  })

  it('numbers draft lines, including blank and trailing lines, while editing a workspace file', () => {
    const view = render(<CodeBody {...props(contents(['first\r\nsecond\r\n'], true), {
      initialEditing: true, saveFile: vi.fn(), wrap: true,
    })} />)
    const lines = () => [...view.container.querySelectorAll('pre[aria-hidden="true"] .line')].map(row => row.textContent)
    expect(lines()).toEqual(['first', 'second', ''])
    fireEvent.change(view.getByRole('textbox'), { target: { value: 'first\n\nlast\n' } })
    expect(lines()).toEqual(['first', '', 'last', ''])
  })

  it('preserves BOM, CRLF and final blank lines through textarea edits', async () => {
    const source = '\ufeff---\r\ntitle: original\r\n---\r\n\r\n'
    const saveFile = vi.fn(async () => {})
    const view = render(<CodeBody {...props(contents([source], true), { saveFile })} />)
    fireEvent.click(view.getByRole('button', { name: en.edit }))
    fireEvent.change(view.getByRole('textbox'), { target: { value: source.replace(/\r\n/g, '\n').replace('original', 'edited') } })
    fireEvent.click(view.getByRole('button', { name: en.save }))
    await waitFor(() => { expect(saveFile).toHaveBeenCalledWith('source.ts', source.replace('original', 'edited'), source) })
  })

  it('edits only a complete file, preserves its final newline, and saves to its owner', async () => {
    const saveFile = vi.fn(async () => {}), reload = vi.fn()
    const view = render(<CodeBody {...props(contents(['original\n']), { saveFile, reload })} />)
    expect(view.queryByRole('button', { name: en.edit })).toBeNull()
    view.rerender(<CodeBody {...props(contents(['original\n'], true), { saveFile, reload })} />)
    fireEvent.click(view.getByRole('button', { name: en.edit }))
    expect((view.getByRole('textbox') as HTMLTextAreaElement).value).toBe('original\n')
    fireEvent.change(view.getByRole('textbox'), { target: { value: 'changed\n' } })
    fireEvent.click(view.getByRole('button', { name: en.save }))
    await waitFor(() => { expect(saveFile).toHaveBeenCalledWith('source.ts', 'changed\n', 'original\n') })
    expect(reload).toHaveBeenCalledOnce()
  })

  it('cancel does not write, and opening another file discards the old editor', () => {
    const saveFile = vi.fn(async () => {})
    const view = render(<CodeBody {...props(contents(['original'], true), { saveFile })} />)
    fireEvent.click(view.getByRole('button', { name: en.edit }))
    fireEvent.change(view.getByRole('textbox'), { target: { value: 'unsaved' } })
    fireEvent.click(view.getByRole('button', { name: en.cancel }))
    expect(saveFile).not.toHaveBeenCalled()
    fireEvent.click(view.getByRole('button', { name: en.edit }))
    view.rerender(<CodeBody {...props(contents(['second'], true), { saveFile, resourceAddress: sessionFileAddress(SESSION, 'other.ts') })} />)
    expect(view.queryByRole('textbox')).toBeNull()
    expect(element(view.container, '.shiki').textContent).toBe('second')
  })

  it('compares a save with the text captured when editing began, even if the preview refreshes', async () => {
    const saveFile = vi.fn(async () => {})
    const view = render(<CodeBody {...props(contents(['original\n'], true), { saveFile })} />)
    fireEvent.click(view.getByRole('button', { name: en.edit }))
    fireEvent.change(view.getByRole('textbox'), { target: { value: 'my edit\n' } })
    view.rerender(<CodeBody {...props(contents(['refreshed\n'], true), { saveFile })} />)
    fireEvent.click(view.getByRole('button', { name: en.save }))
    await waitFor(() => { expect(saveFile).toHaveBeenCalledWith('source.ts', 'my edit\n', 'original\n') })
  })

  it('rejects a malformed file address without starting the highlighter', () => {
    expect(() => CodeBody(props(contents(['plain'], true), { resourceAddress: 'not-a-file-address' }))).toThrow('not a file address')
  })

  it.each([
    [sessionFileAddress(SESSION, 'src/space # question?.TS'), 'typescript'],
    [absoluteFileAddress('C:/project/module.MJS'), 'javascript'],
  ])('selects language from the decoded file address %s', (resourceAddress, language) => {
    const view = render(<CodeBody {...props(contents(['const answer = 42'], true), { resourceAddress })} />)
    expect(view.getByText(language, { exact: true })).toBeTruthy()
    expect(element(view.container, '.shiki').textContent).toBe('const answer = 42')
    expect(view.container.querySelector('[data-line-numbers]')).not.toBeNull()
    const copy = view.getByRole('button', { name: 'Copy' })
    expect(copy.textContent).toBe('')
    expect(view.getAllByRole('button')).toHaveLength(1)
    fireEvent.pointerEnter(copy)
    expect(view.getByRole('tooltip').textContent).toBe('Copy')
  })

  it('carries multiline grammar state across pages and preserves completed lines through settlement', () => {
    const first = 'const before = 1;\n/* open comment'
    const next = 'still a comment\n*/\nconst after = 2;'
    const view = render(<CodeBody {...props(contents([first]))} />)
    const pre = element(view.container, '.shiki')
    const firstLine = element(pre, '.line')
    const copy = view.getByRole('button', { name: 'Copy' })
    view.rerender(<CodeBody {...props(contents([first, next]))} />)
    expect(view.container.querySelectorAll('.md-code-block')).toHaveLength(1)
    expect(element(view.container, '.shiki')).toBe(pre)
    expect(element(pre, '.line')).toBe(firstLine)
    expect(pre.querySelectorAll('.line')).toHaveLength(5)
    expect(view.container.querySelector('[data-line-numbers]')).not.toBeNull()
    const continuation = pre.querySelectorAll('.line').item(2)
    expect(continuation.textContent).toBe('still a comment')
    expect(element(continuation as HTMLElement, 'span').style.color).toBe('var(--shiki-token-comment)')
    expect(pre.textContent).toBe(`${first}\n${next}`)
    view.rerender(<CodeBody {...props(contents([first, next], true))} />)
    expect(element(view.container, '.shiki')).toBe(pre)
    expect(element(pre, '.line')).toBe(firstLine)
    expect(view.getByRole('button', { name: 'Copy' })).toBe(copy)
    const settled = render(<CodeBody {...props(contents([first, next], true))} />)
    expect(tokens(view.container)).toEqual(tokens(settled.container))
  })

  it('highlights the complete source when the last page also reports eof', () => {
    const first = 'const text = `first'
    const last = 'second`;\nconst count = 2;'
    const view = render(<CodeBody {...props(contents([first]))} />)
    const copy = view.getByRole('button', { name: 'Copy' })
    view.rerender(<CodeBody {...props(contents([first, last], true))} />)
    expect(view.container.querySelectorAll('.md-code-block')).toHaveLength(1)
    expect(view.getByRole('button', { name: 'Copy' })).toBe(copy)
    const settled = render(<CodeBody {...props(contents([first, last], true))} />)
    expect(tokens(view.container)).toEqual(tokens(settled.container))
    expect(element(view.container, '.shiki').textContent).toBe(`${first}\n${last}`)
  })

  it('picks up a lazily loaded grammar without losing the source text', async () => {
    const code = 'def answer():\n    return 42'
    const view = render(<CodeBody {...props(contents([code], true), { resourceAddress: sessionFileAddress(SESSION, 'answer.py') })} />)
    expect(element(view.container, 'pre').textContent).toBe(code)
    await waitFor(() => { expect(view.container.querySelector('.shiki')).not.toBeNull() })
    expect(element(view.container, '.shiki').textContent).toBe(code)
    expect(view.container.querySelectorAll('.shiki span[style]').length).toBeGreaterThan(1)
  })

  it.each([['html', '<h1>Source only</h1>'], ['md', '# Source only']])('renders %s as selectable source, not document markup', async (extension, code) => {
    const view = render(<CodeBody {...props(contents([code], true), { resourceAddress: sessionFileAddress(SESSION, `page.${extension}`) })} />)
    await waitFor(() => { expect(view.container.querySelector('.shiki')).not.toBeNull() })
    expect(element(view.container, '.shiki').textContent).toBe(code)
    expect(view.container.querySelector('h1')).toBeNull()
  })

  it('passes localized controls and ignores byte contents outside its loading mode', () => {
    const view = render(<CodeBody {...props(contents(['const a = 1'], true), { t: key => zh[key as keyof typeof zh] })} />)
    expect(view.getByRole('button', { name: '复制' })).toBeTruthy()
    view.rerender(<CodeBody {...props({ kind: 'bytes', data: new TextEncoder().encode('a') })} />)
    expect(view.container.querySelector('.md-code-block')).toBeNull()
  })

  it('keeps a stable inner scrollport while switching wrapping without remounting the highlighter', () => {
    installStyles()
    const code = `const identifier = "${'x'.repeat(300)}";`
    const content = contents([code])
    const view = render(<CodeBody {...props(content)} />)
    const pre = element(view.container, '.shiki')
    const block = element(view.container, '.md-code-block')
    expect(block.getAttribute('data-code-wrap')).toBe('false')
    const scrollport = element(view.container, '[data-code-block-content]')
    expect(getComputedStyle(block).marginTop).toBe('0px')
    expect(getComputedStyle(block).position).toBe('static')
    expect(getComputedStyle(element(view.container, '[data-code-preview]')).height).toBe('100%')
    expect(getComputedStyle(scrollport).display).toBe('block')
    expect(getComputedStyle(scrollport).overflow).toBe('auto')
    expect(getComputedStyle(pre).whiteSpace).toBe('pre')
    expect(getComputedStyle(pre).overflow).toBe('visible')
    expect(getComputedStyle(pre).wordBreak).toBe('normal')
    view.rerender(<CodeBody {...props(content, { wrap: true })} />)
    expect(block.getAttribute('data-code-wrap')).toBe('true')
    expect(view.getAllByRole('button')).toHaveLength(1)
    expect(element(view.container, '.shiki')).toBe(pre)
    expect(element(view.container, '[data-code-block-content]')).toBe(scrollport)
    expect(getComputedStyle(pre).whiteSpace).toBe('pre-wrap')
    expect(getComputedStyle(pre).overflowWrap).toBe('anywhere')
    expect(getComputedStyle(pre).overflow).toBe('visible')
    expect(pre.textContent).toBe(code)
    view.rerender(<CodeBody {...props(content)} />)
    expect(getComputedStyle(pre).whiteSpace).toBe('pre')
    expect(getComputedStyle(pre).overflowWrap).toBe('normal')
  })
})
