// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, expect, it, vi } from 'vitest'
import { MarkdownText } from './markdown-test-components.tsx'
import { markdownLabels } from './labels.client.ts'
import { writeClipboard } from '../src/client/clipboard.ts'

vi.mock('../src/client/clipboard.ts', () => ({ writeClipboard: vi.fn(async () => true) }))
afterEach(() => { cleanup(); vi.restoreAllMocks(); vi.unstubAllGlobals(); vi.clearAllMocks() })

const source = '| Name | Value | Unit | Note |\n| --- | ---: | --- | --- |\n| Example | $x^2$ | m | a, "b" |'
const labels = { ...markdownLabels, table: { copy: 'Copy table', copied: 'Copied', download: 'Download' } }

it.each([false, true])('uses one table viewport with working actions (streaming: %s)', async streaming => {
  const { container } = render(<MarkdownText text={source} labels={labels} streaming={streaming} />)
  const table = container.querySelector('table')!
  const block = container.querySelector('[data-markdown-table]')!
  expect(container.querySelectorAll('table')).toHaveLength(1)
  expect(table.parentElement?.parentElement).toBe(block)
  expect(block.querySelectorAll('[tabindex="0"]')).toHaveLength(1)
  expect(container.querySelector('.md-table-wide')).toBe(table.parentElement)
  fireEvent.click(screen.getByRole('button', { name: 'Copy table' }))
  await waitFor(() => expect(writeClipboard).toHaveBeenCalledTimes(1))
  const [text, html] = vi.mocked(writeClipboard).mock.calls[0]!
  expect(text).toContain('Example\t$x^2$\tm\t"a, ""b"""')
  expect(html).toContain('<math')
  expect(html).not.toContain('Copy table')
  expect(container.querySelector('table')).toBe(table)
})

it('downloads the mounted table as quoted UTF-8 CSV', async () => {
  let csv: Blob | undefined
  vi.stubGlobal('URL', class extends URL {
    static override createObjectURL(blob: Blob) { csv = blob; return 'blob:table-export' }
    static override revokeObjectURL() {}
  })
  const click = vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(() => {})
  render(<MarkdownText text={source} labels={labels} />)
  fireEvent.click(screen.getByRole('button', { name: 'Download CSV' }))
  expect(click).toHaveBeenCalledTimes(1)
  expect(click.mock.instances[0]).toBeInstanceOf(HTMLAnchorElement)
  expect((click.mock.instances[0] as HTMLAnchorElement).download).toBe('table.csv')
  const value = await new Promise<string>((resolve, reject) => {
    const reader = new FileReader()
    reader.onload = () => { resolve(String(reader.result)) }
    reader.onerror = () => { reject(reader.error) }
    reader.readAsText(csv!)
  })
  expect(csv?.type).toBe('text/csv;charset=utf-8')
  expect(value).toContain('"Example","$x^2$","m","a, ""b"""')
})
