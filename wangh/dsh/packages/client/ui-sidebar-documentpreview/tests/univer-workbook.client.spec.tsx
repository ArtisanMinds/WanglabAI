// @vitest-environment jsdom
/** Exercise the normal edit/save/cancel controls against real XLSX bytes and an external AI edit. */
import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, expect, it, vi } from 'vitest'
import { makeTranslate } from '@deepseek-ai/dsh-client-test-runtime'
import { EXCEL_DEFAULTS } from '../src/defaults.ts'
import { en } from '../src/client/excel/locales.ts'
import { convertExcel } from '../src/client/excel/convert.ts'
import { XlsxPreviewArchive } from '../src/client/excel/xlsx-archive.ts'
import type { IWorkbookData } from '@univerjs/core'
import { excelFixture } from './excel-fixture.ts'

const mocked = vi.hoisted(() => ({
  snapshot: undefined as unknown,
  create: vi.fn(), dispose: vi.fn(), editable: vi.fn(), context: vi.fn(), endEditing: vi.fn(), event: vi.fn(), parse: vi.fn(),
}))
vi.mock('@univerjs/presets', () => ({ createUniver: () => ({
  univer: { dispose: mocked.dispose, __getInjector: () => ({ get: () => ({ setContextValue: mocked.context }) }) }, univerAPI: {
    Event: { BeforeCommandExecute: 'BeforeCommandExecute' },
    addEvent: mocked.event.mockReturnValue({ dispose: vi.fn() }),
    createWorkbook: mocked.create.mockImplementation((snapshot: unknown) => {
      mocked.snapshot = snapshot
      return { setEditable: mocked.editable, endEditingAsync: mocked.endEditing, save: () => mocked.snapshot }
    }),
  },
}) }))
vi.mock('@univerjs/preset-sheets-core', () => ({ UniverSheetsCorePreset: (config: unknown) => config }))
vi.mock('../src/client/excel/parse.ts', () => ({ parseExcel: mocked.parse }))
import { UniverWorkbook } from '../src/client/excel/UniverWorkbook.tsx'

afterEach(async () => { cleanup(); await Promise.resolve(); vi.clearAllMocks() })

async function fixture() {
  const data = await excelFixture()
  const preview = await convertExcel(data, 'xlsx', EXCEL_DEFAULTS)
  const readBytes = vi.fn(async () => ({ data, version: '"original"' }))
  const saveBytes = vi.fn(async () => {})
  const reload = vi.fn()
  const onEditingChange = vi.fn()
  return { data, preview, readBytes, saveBytes, reload, onEditingChange, limits: EXCEL_DEFAULTS,
    t: makeTranslate(en), filePath: 'budget.xlsx' }
}

it('saves local edits into the latest same-path AI workbook with its ETag', async () => {
  const props = await fixture()
  const ai = new XlsxPreviewArchive(props.data).writeCells([{ sheetId: '1', row: 3, column: 1, value: 777 }])
  props.readBytes.mockResolvedValue({ data: ai, version: '"ai-version"' })
  mocked.parse.mockResolvedValue(await convertExcel(ai, 'xlsx', EXCEL_DEFAULTS))
  render(<UniverWorkbook {...props} />)
  expect(mocked.editable).toHaveBeenLastCalledWith(false)
  fireEvent.click(screen.getByRole('button', { name: en.edit }))
  expect(mocked.editable).toHaveBeenLastCalledWith(true)
  expect(mocked.context).toHaveBeenLastCalledWith('DISABLE_AUTO_FOCUS', false)
  ;(mocked.snapshot as IWorkbookData).sheets['1']!.cellData![2]![1]!.v = 999
  fireEvent.click(screen.getByRole('button', { name: en.save }))
  await waitFor(() => { expect(props.saveBytes).toHaveBeenCalledOnce() })
  const [path, bytes, version, signal] = props.saveBytes.mock.calls[0] as unknown as [string, Uint8Array<ArrayBuffer>, string, AbortSignal]
  expect(path).toBe('budget.xlsx')
  expect(version).toBe('"ai-version"')
  expect(signal.aborted).toBe(false)
  const result = await convertExcel(bytes, 'xlsx', EXCEL_DEFAULTS)
  const sheet = result.sheets[0]!
  expect(sheet.celldata!.find(cell => cell.r === 2 && cell.c === 1)!.v!.v).toBe(999)
  expect(sheet.celldata!.find(cell => cell.r === 3 && cell.c === 1)!.v!.v).toBe(777)
  expect(props.reload).toHaveBeenCalledOnce()
  expect(screen.getByRole('button', { name: en.edit })).toBeDefined()
})

it('retains the draft and reports a same-cell AI conflict without uploading', async () => {
  const props = await fixture()
  const ai = new XlsxPreviewArchive(props.data).writeCells([{ sheetId: '1', row: 2, column: 1, value: 777 }])
  props.readBytes.mockResolvedValue({ data: ai, version: '"ai-version"' })
  mocked.parse.mockResolvedValue(await convertExcel(ai, 'xlsx', EXCEL_DEFAULTS))
  render(<UniverWorkbook {...props} />)
  fireEvent.click(screen.getByRole('button', { name: en.edit }))
  ;(mocked.snapshot as IWorkbookData).sheets['1']!.cellData![2]![1]!.v = 999
  fireEvent.click(screen.getByRole('button', { name: en.save }))
  expect((await screen.findByRole('alert')).textContent).toBe(en.conflict)
  expect(props.saveBytes).not.toHaveBeenCalled()
  expect((mocked.snapshot as IWorkbookData).sheets['1']!.cellData![2]![1]!.v).toBe(999)
  expect(mocked.editable).toHaveBeenLastCalledWith(true)
  expect(props.onEditingChange).toHaveBeenLastCalledWith(true)
})

it('retains local edits after a conditional upload rejects a newer revision', async () => {
  const props = await fixture()
  props.saveBytes.mockRejectedValue(new Error('conflict'))
  mocked.parse.mockResolvedValue(props.preview)
  render(<UniverWorkbook {...props} />)
  fireEvent.click(screen.getByRole('button', { name: en.edit }))
  ;(mocked.snapshot as IWorkbookData).sheets['1']!.cellData![2]![1]!.v = 999
  fireEvent.click(screen.getByRole('button', { name: en.save }))
  expect((await screen.findByRole('alert')).textContent).toBe(en.conflict)
  expect(props.reload).not.toHaveBeenCalled()
  expect(mocked.editable).toHaveBeenLastCalledWith(true)
  expect((mocked.snapshot as IWorkbookData).sheets['1']!.cellData![2]![1]!.v).toBe(999)
})

it('cancels back to the source without writing and disposes the previous Univer instance', async () => {
  const props = await fixture()
  render(<UniverWorkbook {...props} />)
  fireEvent.click(screen.getByRole('button', { name: en.edit }))
  ;(mocked.snapshot as IWorkbookData).sheets['1']!.cellData![2]![1]!.v = 999
  fireEvent.click(screen.getByRole('button', { name: en.cancel }))
  expect(mocked.create).toHaveBeenCalledTimes(2)
  await waitFor(() => { expect(mocked.dispose).toHaveBeenCalledOnce() })
  expect(props.readBytes).not.toHaveBeenCalled()
  expect(props.saveBytes).not.toHaveBeenCalled()
  expect((mocked.snapshot as IWorkbookData).sheets['1']!.cellData![2]![1]!.v).toBe(12000)
})

it('aborts a pending save when its file closes and never sends its late bytes', async () => {
  const props = await fixture()
  let finish!: (value: { data: Uint8Array<ArrayBuffer>; version: string }) => void
  props.readBytes.mockReturnValue(new Promise(resolve => { finish = resolve }))
  mocked.parse.mockResolvedValue(props.preview)
  const view = render(<UniverWorkbook {...props} />)
  fireEvent.click(screen.getByRole('button', { name: en.edit }))
  ;(mocked.snapshot as IWorkbookData).sheets['1']!.cellData![2]![1]!.v = 999
  fireEvent.click(screen.getByRole('button', { name: en.save }))
  await waitFor(() => { expect(props.readBytes).toHaveBeenCalledOnce() })
  const signal = (props.readBytes.mock.calls[0] as unknown as [string, AbortSignal])[1]
  view.unmount()
  expect(signal.aborted).toBe(true)
  await act(async () => { finish({ data: props.data, version: '"late"' }) })
  expect(props.saveBytes).not.toHaveBeenCalled()
})
