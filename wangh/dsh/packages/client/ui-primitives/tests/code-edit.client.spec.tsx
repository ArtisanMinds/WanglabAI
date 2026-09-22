// @vitest-environment jsdom
import { act, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { cleanup } from '@testing-library/react'
import { useState } from 'react'
import { CodeBlock } from '../src/markdown/CodeBlock.tsx'
import { MarkdownText } from '../src/markdown/MarkdownText.tsx'
import { parseGfmWithMath } from '../src/markdown/parse.ts'
import { replaceMarkdownCode } from '../src/markdown/code-edit.ts'
import type { Code, RootContent } from 'mdast'

afterEach(cleanup)

function codeNode(text: string): Code {
  const pending: RootContent[] = [...parseGfmWithMath(text).children]
  while (pending.length > 0) {
    const node = pending.shift()!
    if (node.type === 'code') return node
    if ('children' in node) pending.unshift(...node.children as RootContent[])
  }
  throw new Error('Code block missing')
}

describe('code editing', () => {
  it.each([
    'Before\n\n```js\nold\n```\n\nAfter',
    '> ```js\n> old\n> ```\n\nAfter',
    '- ```js\n  old\n  ```\n\nAfter',
    '> - ```js\n>   old\n>   ```\n\nAfter',
    'Before\n\n    old\n\nAfter',
    '$x^2$\n\n```js\nold\n```\n\nAfter',
  ])('preserves surrounding Markdown and nested containers: %s', text => {
    const result = replaceMarkdownCode(text, codeNode(text), 'const x = `value`\n\nnext')
    expect(codeNode(result).value).toBe('const x = `value`\n\nnext')
    expect(result.endsWith('After')).toBe(true)
    if (text.startsWith('Before')) expect(result.startsWith('Before\n\n')).toBe(true)
  })

  it('expands fences around embedded fences and preserves trailing blank lines', () => {
    const original = '```md\nold\n```'
    const value = '```js\nx\n```\n'
    expect(codeNode(replaceMarkdownCode(original, codeNode(original), value)).value).toBe(value)
  })

  it('saves only the selected code block and offers cancel without saving', async () => {
    const text = 'Before\n\n```js\nold\n```\n\nAfter'
    const onTextChange = vi.fn(async () => {})
    render(<MarkdownText text={text} onTextChange={onTextChange} />)
    fireEvent.click(screen.getByRole('button', { name: '编辑代码' }))
    fireEvent.change(screen.getByRole('textbox'), { target: { value: 'cancelled' } })
    fireEvent.click(screen.getByRole('button', { name: '取消' }))
    expect(onTextChange).not.toHaveBeenCalled()
    fireEvent.click(screen.getByRole('button', { name: '编辑代码' }))
    fireEvent.change(screen.getByRole('textbox'), { target: { value: 'new' } })
    fireEvent.click(screen.getByRole('button', { name: '保存' }))
    await waitFor(() => expect(onTextChange).toHaveBeenCalledWith('Before\n\n```js\nnew\n```\n\nAfter'))
    await waitFor(() => expect(screen.queryByRole('textbox')).toBeNull())
  })

  it('retains a failed draft and the baseline captured when the editor opened', async () => {
    const save = vi.fn(async () => { throw new Error('conflict') })
    const nextSave = vi.fn(async () => {})
    const view = render(<CodeBlock code="old\n" onSave={save} />)
    fireEvent.click(screen.getByRole('button', { name: '编辑代码' }))
    fireEvent.change(screen.getByRole('textbox'), { target: { value: 'mine' } })
    view.rerender(<CodeBlock code="theirs\n" onSave={nextSave} />)
    fireEvent.click(screen.getByRole('button', { name: '保存' }))
    await waitFor(() => expect(screen.getByRole('alert').textContent).toContain('conflict'))
    expect((screen.getByRole('textbox') as HTMLTextAreaElement).value).toBe('mine')
    expect(save).toHaveBeenCalledWith('mine')
    expect(nextSave).not.toHaveBeenCalled()
  })

  it('updates controlled wrapping and portals the state tooltip outside the frosted toolbar', async () => {
    function Sample() {
      const [wrap, setWrap] = useState(false)
      return <CodeBlock code="text\n" wrap={wrap} onWrapChange={setWrap} />
    }
    render(<Sample />)
    const button = screen.getByRole('button', { name: '自动换行 - 关闭' })
    fireEvent.click(button)
    expect(screen.getByRole('button', { name: '自动换行 - 开启' }).getAttribute('aria-pressed')).toBe('true')
    await act(async () => { fireEvent.mouseEnter(button) })
    expect(screen.getByRole('tooltip').parentElement).toBe(document.body)
    expect(screen.getByRole('tooltip').textContent).toBe('自动换行 - 开启')
  })
})
