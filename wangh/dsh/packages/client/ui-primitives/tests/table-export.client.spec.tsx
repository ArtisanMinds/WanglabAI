// @vitest-environment jsdom
import { act, cleanup, fireEvent, render, waitFor } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { MarkdownText } from '../src/markdown/MarkdownText.tsx'
import { spreadsheetCell, tableDelimitedText } from '../src/markdown/table-export.ts'
import { writeClipboard } from '../src/clipboard.ts'

afterEach(() => { cleanup(); vi.unstubAllGlobals(); vi.restoreAllMocks(); vi.useRealTimers() })

function readBlob(blob: Blob): Promise<string> {
  return new Promise((resolve, reject) => {
    const reader = new FileReader()
    reader.onload = () => { resolve(String(reader.result)) }
    reader.onerror = () => { reject(reader.error) }
    reader.readAsText(blob)
  })
}

describe('spreadsheet table actions', () => {
  it('copies rendered cells as tabular HTML and TSV without Markdown or toolbar labels', async () => {
    const payloads: Record<string, Blob>[] = []
    vi.stubGlobal('ClipboardItem', class {
      constructor(data: Record<string, Blob>) { payloads.push(data) }
    })
    const write = vi.fn().mockResolvedValue(undefined)
    vi.stubGlobal('navigator', { clipboard: { write } })
    const view = render(<MarkdownText text={'| 名称 | 值 |\n| --- | ---: |\n| **均值**, "样本" | -2.5 |\n| [链接](https://example.com) | 3 |'}
      codeLabels={{ copyLabel: 'Copy', copiedLabel: 'Copied' }} mediaActions={{ downloadLabel: 'Download', previewLabel: 'Preview' }} />)
    fireEvent.click(view.getByRole('button', { name: 'Copy' }))
    await waitFor(() => expect(view.getByRole('button', { name: 'Copied' })).toBeTruthy())
    expect(await readBlob(payloads[0]!['text/plain']!)).toBe('名称\t值\r\n"均值, ""样本"""\t-2.5\r\n链接\t3')
    const html = new DOMParser().parseFromString(await readBlob(payloads[0]!['text/html']!), 'text/html')
    expect(html.querySelectorAll('table tr')).toHaveLength(3)
    expect(html.querySelector('strong')?.textContent).toBe('均值')
    expect(html.querySelector('a')?.href).toBe('https://example.com/')
    expect(html.querySelector('button, svg, [data-copy-ignore]')).toBeNull()
    expect(view.getByRole('button', { name: 'Download CSV' })).toBeTruthy()
  })

  it('downloads the current table as Unicode CSV with escaped quotes and CRLF rows', async () => {
    const blobs: Blob[] = []
    const createObjectURL = vi.fn((blob: Blob) => { blobs.push(blob); return 'blob:table' })
    const revokeObjectURL = vi.fn()
    vi.stubGlobal('URL', { createObjectURL, revokeObjectURL })
    const click = vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(() => {})
    const view = render(<MarkdownText text={'| 字段 | 数值 |\n| --- | --- |\n| 旧值 | 1 |'} />)
    view.rerender(<MarkdownText text={'| 字段 | 数值 |\n| --- | --- |\n| 新值, "中文" | 2 |'} />)
    fireEvent.click(view.getByRole('button', { name: '下载 CSV' }))
    expect((click.mock.contexts[0] as HTMLAnchorElement).download).toBe('table.csv')
    expect(blobs[0]?.type).toBe('text/csv;charset=utf-8')
    const csv = await readBlob(blobs[0]!)
    expect(csv.replace(/^\uFEFF/u, '')).toBe('"字段","数值"\r\n"新值, ""中文""","2"')
    expect(createObjectURL).toHaveBeenCalledOnce()
    await waitFor(() => expect(revokeObjectURL).toHaveBeenCalledWith('blob:table'), { timeout: 2000 })
  })

  it('preserves tabs and newlines inside cells and does not double KaTeX formulas', () => {
    const view = render(<MarkdownText text={'| Math | Value |\n| --- | --- |\n| $x^2$ | 1 |'} />)
    const table = view.getByRole('table') as HTMLTableElement
    table.rows[1]!.cells[1]!.textContent = 'first\tsecond\nnext'
    expect(tableDelimitedText(table, '\t')).toBe('Math\tValue\r\n$x^2$\t"first\tsecond\nnext"')
    expect(tableDelimitedText(table, ',')).toBe('"Math","Value"\r\n"$x^2$","first\tsecond\nnext"')
  })

  it('exports model-authored formulas as data while preserving signed numbers', () => {
    expect(spreadsheetCell('=HYPERLINK("https://example.com")')).toBe('\'=HYPERLINK("https://example.com")')
    expect(spreadsheetCell('+SUM(A1:A2)')).toBe("'+SUM(A1:A2)")
    expect(spreadsheetCell('-2.5')).toBe('-2.5')
    expect(spreadsheetCell('+2.5e-3')).toBe('+2.5e-3')
  })

  it('retains plain-text copying when a browser rejects rich clipboard data', async () => {
    vi.stubGlobal('ClipboardItem', class {})
    const write = vi.fn().mockRejectedValue(new Error('Unsupported rich clipboard'))
    const writeText = vi.fn().mockResolvedValue(undefined)
    vi.stubGlobal('navigator', { clipboard: { write, writeText } })
    await expect(writeClipboard('x^2', '<math/>')).resolves.toBe(true)
    expect(writeText).toHaveBeenCalledWith('x^2')
  })

  it('cleans copy feedback on unmount without leaving state updates', async () => {
    vi.useFakeTimers()
    let complete!: () => void
    vi.stubGlobal('navigator', { clipboard: { writeText: () => new Promise<void>(resolve => { complete = resolve }) } })
    const view = render(<MarkdownText text={'| A |\n| --- |\n| B |'} />)
    fireEvent.click(view.getByRole('button', { name: '复制' }))
    view.unmount()
    await act(async () => { complete(); await Promise.resolve() })
    expect(vi.getTimerCount()).toBe(0)
  })
})
