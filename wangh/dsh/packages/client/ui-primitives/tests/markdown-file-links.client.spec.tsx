// @vitest-environment jsdom
import { cleanup, fireEvent, render } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { MarkdownText } from '../src/markdown/MarkdownText.tsx'

afterEach(cleanup)

describe('Markdown workspace file links', () => {
  it.each([
    ['reports/budget.docx', 'reports/budget.docx'],
    ['/workspace/reports/budget.docx', '/workspace/reports/budget.docx'],
    ['sandbox:/workspace/reports/budget.docx', '/workspace/reports/budget.docx'],
    ['reports/%E5%86%B3%E7%AE%97%20%E8%AF%B4%E6%98%8E.docx', 'reports/决算 说明.docx'],
    ['src/main.ts#L24-L30', 'src/main.ts'],
    ['C:%5Cwork%5Cbudget.docx', 'C:\\work\\budget.docx'],
  ])('opens %s without requiring files produced in this turn', (target, path) => {
    const openFile = vi.fn()
    const view = render(<MarkdownText text={`[下载生成的文件](${target})`}
      mediaActions={{ downloadLabel: '下载', previewLabel: '预览', openFile }} />)
    const link = view.getByRole('button', { name: '下载生成的文件' })
    expect(link.getAttribute('title')).toBe(path)
    fireEvent.click(link)
    expect(openFile).toHaveBeenCalledExactlyOnceWith(path)
    expect(link.getAttribute('data-copy-href')).toBe(target)
  })

  it('uses the same opener for reference links and keeps code labels free of nested controls', () => {
    const openFile = vi.fn()
    const resolve = vi.fn()
    const view = render(<MarkdownText
      text={'[下载 `决算说明.docx`][report]\n\n[report]: reports/决算说明.docx'}
      fileMentions={{ resolve }} mediaActions={{ downloadLabel: '下载', previewLabel: '预览', openFile }} />)
    fireEvent.click(view.getByRole('button', { name: '下载 决算说明.docx' }))
    expect(openFile).toHaveBeenCalledExactlyOnceWith('reports/决算说明.docx')
    expect(resolve).not.toHaveBeenCalled()
    expect(view.container.querySelector('button button')).toBeNull()
  })

  it.each([
    'javascript:alert', '%6Aavascript:alert', 'data:text/plain,hi',
    'file:///etc/passwd', 'vscode:open', '//other.example/file.docx',
    '%2F%2Fother.example/file.docx', '%5C%5Cserver%5Cfile', 'sandbox://other/file.docx',
    'file%00.docx', 'file%ZZ.docx', '#L2', 'file.ts?raw=1', 'file.ts#heading',
    'file.ts#L0', 'file.ts#L3-L2', 'file.ts#L9007199254740992',
  ])('does not pass unsupported destination %s to the workspace', (target) => {
    const openFile = vi.fn()
    const view = render(<MarkdownText text={`[file](${target})`}
      mediaActions={{ downloadLabel: 'Download', previewLabel: 'Preview', openFile }} />)
    expect(view.getByText('file')).toBeTruthy()
    expect(view.container.querySelector('a, button')).toBeNull()
    expect(openFile).not.toHaveBeenCalled()
  })

  it('preserves authenticated file downloads and external links', () => {
    const openFile = vi.fn()
    const src = '/api/v1/files/file-123/content'
    const view = render(<MarkdownText
      text={`[document](${src}) [Download](${src}?attachment=true) [web](https://example.com) [mail](mailto:a@example.com)`}
      mediaActions={{ downloadLabel: 'Download', previewLabel: 'Preview', openFile }} />)
    fireEvent.click(view.getByRole('link', { name: 'document' }))
    expect(openFile).toHaveBeenCalledExactlyOnceWith(src)
    expect(view.getByRole('link', { name: 'Download' }).hasAttribute('download')).toBe(true)
    expect(view.getByRole('link', { name: 'web' }).getAttribute('rel')).toBe('noopener noreferrer')
    expect(view.getByRole('link', { name: 'mail' }).getAttribute('href')).toBe('mailto:a@example.com')
  })

  it('waits for settlement, uses the current conversation opener, and stays inert without one', () => {
    const first = vi.fn()
    const second = vi.fn()
    const text = '[report](reports/budget.docx)\n\nmore\n\n'
    const media = { downloadLabel: 'Download', previewLabel: 'Preview', openFile: first }
    const view = render(<MarkdownText text={text} streaming mediaActions={media} />)
    expect(view.queryByRole('button')).toBeNull()
    view.rerender(<MarkdownText text={text} mediaActions={media} />)
    fireEvent.click(view.getByRole('button', { name: 'report' }))
    expect(first).toHaveBeenCalledOnce()
    view.rerender(<MarkdownText text={text} mediaActions={{ ...media, openFile: second }} />)
    fireEvent.click(view.getByRole('button', { name: 'report' }))
    expect(second).toHaveBeenCalledOnce()
    expect(first).toHaveBeenCalledOnce()
    view.rerender(<MarkdownText text={text} />)
    expect(view.queryByRole('button')).toBeNull()
  })
})
