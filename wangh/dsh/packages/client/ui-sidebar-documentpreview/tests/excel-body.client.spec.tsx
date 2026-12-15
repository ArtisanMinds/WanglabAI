// @vitest-environment jsdom
/** Excel preview lifecycle and read-only renderer settings. */
import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { useState } from 'react'
import { afterEach, expect, it, vi } from 'vitest'
import { makeTranslate } from '@deepseek-ai/dsh-client-test-runtime'
import { EXCEL_DEFAULTS } from '../src/defaults.ts'
import { en, zh } from '../src/client/excel/locales.ts'
import type { ExcelBodyProps, LoadedExcelBodyProps } from '../src/client/excel/LazyExcelBody.tsx'

const mocked = vi.hoisted(() => ({ parse: vi.fn(), workbook: vi.fn((_props: unknown) => null), univer: vi.fn() }))
vi.mock('../src/client/excel/parse.ts', () => ({ parseExcel: mocked.parse }))
vi.mock('@fortune-sheet/react', () => ({ Workbook: mocked.workbook }))
vi.mock('../src/client/excel/UniverWorkbook.tsx', () => ({ PendingUniverWorkbook: ({ workbook, loading, onEditingChange }: {
  workbook?: { value: typeof value }; loading: React.ReactNode; onEditingChange: (editing: boolean) => void
}) => {
  const [editing, setEditing] = useState(false)
  mocked.univer(workbook)
  if (workbook === undefined) return loading
  mocked.workbook(workbook.value)
  const changeEditing = (value: boolean) => { setEditing(value); onEditingChange(value) }
  return <div>
    <span>{workbook.value.sheets[0]?.name}</span>
    {editing ? <><input aria-label={en.title} defaultValue="" /><button onClick={() => { changeEditing(false) }}>{en.cancel}</button></>
      : <button onClick={() => { changeEditing(true) }}>{en.edit}</button>}
  </div>
} }))
import { ExcelBody } from '../src/client/excel/excel.tsx'
import { LazyExcelBody } from '../src/client/excel/LazyExcelBody.tsx'
import { LoadingIndicator } from '../src/client/LoadingIndicator.tsx'

const props = { content: { kind: 'bytes', data: new Uint8Array([1]) }, limits: EXCEL_DEFAULTS, t: makeTranslate(en), resourceAddress: 'dsh-resource://file/session/s1/book.xls' } as ExcelBodyProps
const loadedProps = { ...props, format: 'xls', filePath: 'book.xls', loading: <LoadingIndicator label={en.loading} /> } satisfies LoadedExcelBodyProps
const value = { sheets: [{ name: 'Budget', celldata: [] }], missingResults: 0, unsupportedFeatures: [] }
const formulaValue = { sheets: [{ name: 'Budget', celldata: [{ r: 0, c: 0, v: { f: '=SUM(1,2)', m: '' } }] }], missingResults: 1, unsupportedFeatures: [] }
afterEach(() => { cleanup(); vi.resetAllMocks(); vi.unstubAllGlobals(); vi.restoreAllMocks() })

it('refreshes the existing workbook on pane resize and disconnects on file replacement and unmount', async () => {
  const observers: { callback: ResizeObserverCallback; observe: ReturnType<typeof vi.fn>; disconnect: ReturnType<typeof vi.fn> }[] = []
  vi.stubGlobal('ResizeObserver', class {
    observe = vi.fn()
    disconnect = vi.fn()
    constructor(callback: ResizeObserverCallback) { observers.push({ callback, observe: this.observe, disconnect: this.disconnect }) }
  })
  const dispatch = vi.spyOn(window, 'dispatchEvent')
  mocked.parse.mockResolvedValue(value)
  const view = render(<ExcelBody {...loadedProps} />)
  await waitFor(() => { expect(observers).toHaveLength(1) })
  const first = observers[0]!
  expect(first.observe).toHaveBeenCalledWith(view.container.querySelector('[data-excel-preview] > div'))
  act(() => { first.callback([], {} as ResizeObserver) })
  expect(dispatch).toHaveBeenCalledWith(expect.objectContaining({ type: 'resize' }))
  expect(mocked.workbook).toHaveBeenCalledOnce()
  expect(mocked.parse).toHaveBeenCalledOnce()
  view.rerender(<ExcelBody {...loadedProps} content={{ kind: 'bytes', data: new Uint8Array([2]) }} />)
  await waitFor(() => { expect(observers).toHaveLength(2) })
  expect(first.disconnect).toHaveBeenCalledOnce()
  view.unmount()
  expect(observers[1]!.disconnect).toHaveBeenCalledOnce()
})

it('shows loading then a workbook with editing and recalculation disabled', async () => {
  mocked.parse.mockResolvedValue(formulaValue)
  const view = render(<ExcelBody {...loadedProps} />)
  expect(screen.getByRole('status', { name: en.loading })).toBeDefined()
  await waitFor(() => { expect(mocked.workbook).toHaveBeenCalledOnce() })
  expect(screen.getByRole('button', { name: en.formulaWarning })).toBeDefined()
  expect(screen.queryByRole('note')).toBeNull()
  expect(mocked.workbook.mock.calls[0]![0]).toMatchObject({ data: formulaValue.sheets, allowEdit: false, forceCalculation: false, showToolbar: false, showSheetTabs: true, lang: 'en', cellContextMenu: ['copy'] })
  const signal = mocked.parse.mock.calls[0]![3] as AbortSignal
  view.unmount()
  expect(signal.aborted).toBe(true)
})

it('opens the formula warning by touch and closes it on an outside press', async () => {
  vi.stubGlobal('ResizeObserver', class {
    observe() {}
    unobserve() {}
    disconnect() {}
  })
  mocked.parse.mockResolvedValue(formulaValue)
  const view = render(<ExcelBody {...loadedProps} />)
  const warning = await screen.findByRole('button', { name: en.formulaWarning })
  fireEvent.pointerEnter(warning, { pointerType: 'touch' })
  fireEvent.pointerDown(warning, { pointerType: 'touch' })
  expect(document.querySelector('[role="tooltip"]')).toBeNull()
  fireEvent.click(warning)
  expect(document.querySelector('[role="tooltip"]')?.textContent).toBe(en.formulaWarning)
  expect(view.container.querySelector('[role="tooltip"]')).toBeNull()
  fireEvent.pointerDown(document.body, { pointerType: 'touch' })
  expect(document.querySelector('[role="tooltip"]')).toBeNull()
})

it.each([en, zh])('lists only detected unsupported content and clears the notice on file replacement', async (dictionary) => {
  const t = makeTranslate(dictionary)
  mocked.parse.mockResolvedValueOnce({ ...formulaValue, unsupportedFeatures: ['charts', 'images', 'shapes', 'conditionalFormatting'] })
    .mockResolvedValueOnce(value)
  const view = render(<ExcelBody {...loadedProps} t={t} />)
  const notice = await screen.findByRole('note')
  expect(notice.textContent).toBe(t('unsupportedNotice', {
    features: [dictionary.charts, dictionary.images, dictionary.shapes, dictionary.conditionalFormatting].join(dictionary.featureSeparator),
  }))
  expect(screen.getByRole('button', { name: dictionary.formulaWarning })).toBeDefined()
  view.rerender(<ExcelBody {...loadedProps} t={t} content={{ kind: 'bytes', data: new Uint8Array([2]) }} />)
  await waitFor(() => { expect(mocked.workbook).toHaveBeenCalledTimes(2) })
  expect(screen.queryByRole('note')).toBeNull()
})

it('does not list undetected unsupported features', async () => {
  mocked.parse.mockResolvedValueOnce({ ...value, unsupportedFeatures: ['charts'] })
  render(<ExcelBody {...loadedProps} />)
  expect((await screen.findByRole('note')).textContent).toBe(makeTranslate(en)('unsupportedNotice', { features: en.charts }))
})

it('ignores a retired file result and cancels parsing when the bytes change', async () => {
  let finish!: (value: unknown) => void
  mocked.parse.mockReturnValueOnce(new Promise((resolve) => { finish = resolve })).mockResolvedValueOnce(value)
  const view = render(<ExcelBody {...loadedProps} />)
  const signal = mocked.parse.mock.calls[0]![3] as AbortSignal
  view.rerender(<ExcelBody {...loadedProps} content={{ kind: 'bytes', data: new Uint8Array([2]) }} />)
  await waitFor(() => { expect(mocked.workbook).toHaveBeenCalledTimes(1) })
  expect(signal.aborted).toBe(true)
  finish(value)
  await waitFor(() => { expect(mocked.workbook).toHaveBeenCalledTimes(1) })
})

it('reuses an XLSX parse only after a fresh read of identical bytes in the same document', async () => {
  const cache = {}
  mocked.parse.mockResolvedValue(value)
  const open = async (byte: number, address = loadedProps.resourceAddress) => {
    const view = render(<ExcelBody {...loadedProps} format="xlsx" resourceAddress={address}
      cache={cache} content={{ kind: 'bytes', data: new Uint8Array([byte]) }} />)
    await screen.findByText('Budget')
    view.unmount()
  }
  await open(1)
  await open(1)
  expect(mocked.parse).toHaveBeenCalledOnce()
  await open(2)
  await open(2, 'dsh-resource://file/session/s2/book.xlsx')
  expect(mocked.parse).toHaveBeenCalledTimes(3)
})

it('reuses the successful XLSX preview across repeated edit and cancel actions', async () => {
  mocked.parse.mockResolvedValue(value)
  render(<ExcelBody {...loadedProps} format="xlsx" />)
  for (let cycle = 0; cycle < 2; cycle++) {
    fireEvent.click(await screen.findByRole('button', { name: en.edit }))
    fireEvent.change(screen.getByRole('textbox', { name: en.title }), { target: { value: 'Local draft' } })
    fireEvent.click(screen.getByRole('button', { name: en.cancel }))
    expect(screen.getByText('Budget')).toBeDefined()
    expect(screen.queryByRole('status')).toBeNull()
  }
  await act(async () => {})
  expect(mocked.parse).toHaveBeenCalledOnce()
})

it('retains an editable draft during external updates and parses only the latest bytes after cancel', async () => {
  const latest = { ...value, sheets: [{ name: 'Latest AI revision', celldata: [] }] }
  mocked.parse.mockResolvedValueOnce(value).mockResolvedValueOnce(latest)
  const view = render(<ExcelBody {...loadedProps} format="xlsx" />)
  fireEvent.click(await screen.findByRole('button', { name: en.edit }))
  const draft = screen.getByRole('textbox', { name: en.title })
  fireEvent.change(draft, { target: { value: 'Local draft' } })
  view.rerender(<ExcelBody {...loadedProps} format="xlsx" content={{ kind: 'bytes', data: new Uint8Array([2]) }} />)
  const latestBytes = new Uint8Array([3])
  view.rerender(<ExcelBody {...loadedProps} format="xlsx" content={{ kind: 'bytes', data: latestBytes }} />)
  expect(screen.getByRole('textbox', { name: en.title })).toBe(draft)
  expect((draft as HTMLInputElement).value).toBe('Local draft')
  expect(mocked.parse).toHaveBeenCalledOnce()
  fireEvent.click(screen.getByRole('button', { name: en.cancel }))
  await screen.findByText('Latest AI revision')
  expect(mocked.parse).toHaveBeenCalledTimes(2)
  expect(mocked.parse.mock.calls[1]![0]).toBe(latestBytes)
})

it('preserves the draft until cancel and then enforces tightened parser limits', async () => {
  mocked.parse.mockResolvedValueOnce(value).mockRejectedValueOnce(new Error('tooLarge'))
  const view = render(<ExcelBody {...loadedProps} format="xlsx" />)
  fireEvent.click(await screen.findByRole('button', { name: en.edit }))
  const draft = screen.getByRole('textbox', { name: en.title })
  fireEvent.change(draft, { target: { value: 'Local draft' } })
  const limits = { ...EXCEL_DEFAULTS, maxBytes: 0 }
  view.rerender(<ExcelBody {...loadedProps} format="xlsx" limits={limits} />)
  expect(screen.getByRole('textbox', { name: en.title })).toBe(draft)
  expect((draft as HTMLInputElement).value).toBe('Local draft')
  expect(mocked.parse).toHaveBeenCalledOnce()
  fireEvent.click(screen.getByRole('button', { name: en.cancel }))
  await screen.findByText(en.tooLarge)
  expect(mocked.parse).toHaveBeenCalledTimes(2)
  expect(mocked.parse.mock.calls[1]![2]).toEqual(limits)
  expect(screen.queryByRole('button', { name: en.edit })).toBeNull()
})

it('reuses equal limits and reparses when any parser limit or the format changes', async () => {
  mocked.parse.mockResolvedValue(value)
  const view = render(<ExcelBody {...loadedProps} />)
  await waitFor(() => { expect(mocked.workbook).toHaveBeenCalledOnce() })
  view.rerender(<ExcelBody {...loadedProps} limits={{ ...EXCEL_DEFAULTS }} />)
  expect(mocked.parse).toHaveBeenCalledOnce()
  let count = 1
  for (const key of ['maxBytes', 'maxCells', 'timeoutMs'] as const) {
    view.rerender(<ExcelBody {...loadedProps} limits={{ ...EXCEL_DEFAULTS, [key]: EXCEL_DEFAULTS[key] - 1 }} />)
    count++
    await waitFor(() => { expect(mocked.parse).toHaveBeenCalledTimes(count) })
  }
  view.rerender(<ExcelBody {...loadedProps} format="csv" />)
  await waitFor(() => { expect(mocked.parse).toHaveBeenCalledTimes(5) })
  expect(mocked.parse.mock.calls.at(-1)![1]).toBe('csv')
})

it.each(['invalid', 'tooLarge', 'timeout', 'encoding', 'unexpected'])('shows localized %s errors and retries explicitly', async (error) => {
  mocked.parse.mockRejectedValueOnce(new Error(error)).mockResolvedValueOnce(value)
  render(<ExcelBody {...loadedProps} />)
  const key = error === 'tooLarge' || error === 'timeout' || error === 'encoding' ? error : 'invalid'
  await screen.findByText(en[key])
  fireEvent.click(screen.getByRole('button', { name: en.retry }))
  await waitFor(() => { expect(mocked.workbook).toHaveBeenCalledOnce() })
  expect(mocked.parse).toHaveBeenCalledTimes(2)
})

it('rejects non-byte content without allocating a parser', () => {
  render(<ExcelBody {...loadedProps} content={{ kind: 'text', text: '', pages: [], eof: true }} />)
  expect(screen.getByRole('alert').textContent).toBe(en.invalid)
  expect(mocked.parse).not.toHaveBeenCalled()
})

it('starts the XLSX renderer while the authorized file read is pending', async () => {
  mocked.parse.mockResolvedValue(value)
  const workbookProps = {
    ...props, resourceAddress: 'dsh-resource://file/session/s1/book.xlsx',
    content: { kind: 'renderer', revision: 1, reload: vi.fn(), failed: vi.fn(), loaded: vi.fn() } as const,
  }
  const view = render(<LazyExcelBody {...workbookProps} />)
  await waitFor(() => { expect(mocked.univer).toHaveBeenCalledWith(undefined) })
  expect(screen.getByRole('status', { name: en.loading })).toBeDefined()
  expect(mocked.parse).not.toHaveBeenCalled()
  view.rerender(<LazyExcelBody {...workbookProps} content={props.content} />)
  await screen.findByText('Budget')
  expect(mocked.parse).toHaveBeenCalledOnce()
})

it.each(['xlsx', 'xls', 'csv', 'tsv'])('loads the spreadsheet chunk for %s', async (format) => {
  mocked.parse.mockResolvedValue(value)
  render(<LazyExcelBody {...props} resourceAddress={`dsh-resource://file/session/s1/book.${format}`} />)
  await waitFor(() => { expect(mocked.workbook).toHaveBeenCalledOnce() })
  expect(screen.queryByRole('button', { name: en.formulaWarning })).toBeNull()
  expect(mocked.parse.mock.calls[0]![1]).toBe(format)
})

it('uses generic guidance for non-Error failures and ignores rejection after unmount', async () => {
  mocked.parse.mockRejectedValueOnce('parser failure')
  const view = render(<ExcelBody {...loadedProps} />)
  await screen.findByText(en.invalid)
  view.unmount()
  let reject!: (error: Error) => void
  mocked.parse.mockReturnValueOnce(new Promise((_resolve, fail) => { reject = fail }))
  const pending = render(<ExcelBody {...loadedProps} />)
  const signal = mocked.parse.mock.calls[1]![3] as AbortSignal
  pending.unmount()
  reject(new Error('closed'))
  await waitFor(() => { expect(signal.aborted).toBe(true) })
})
