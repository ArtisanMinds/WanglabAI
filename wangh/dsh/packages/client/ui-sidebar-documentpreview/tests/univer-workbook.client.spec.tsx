// @vitest-environment jsdom
/** Exercise the normal edit/save/cancel controls against real XLSX bytes and an external AI edit. */
import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { useState } from 'react'
import { afterEach, expect, it, vi } from 'vitest'
import { makeTranslate } from '@deepseek-ai/dsh-client-test-runtime'
import { EXCEL_DEFAULTS } from '../src/defaults.ts'
import { en, zh } from '../src/client/excel/locales.ts'
import { convertExcel } from '../src/client/excel/convert.ts'
import { XlsxPreviewArchive } from '../src/client/excel/xlsx-archive.ts'
import type { IWorkbookData } from '@univerjs/core'
import { excelFixture } from './excel-fixture.ts'
import { byteResult, documentSlots, harness } from './fixtures.client.ts'

const mocked = vi.hoisted(() => ({
  snapshot: undefined as unknown,
  isCellEditing: vi.fn(() => false),
  create: vi.fn(), dispose: vi.fn(), editable: vi.fn(), context: vi.fn(), endEditing: vi.fn(), event: vi.fn(), parse: vi.fn(), locale: vi.fn(),
}))
vi.mock('@univerjs/presets', () => ({ createUniver: () => ({
  univer: { dispose: mocked.dispose, __getInjector: () => ({ get: () => ({ setContextValue: mocked.context }) }) }, univerAPI: {
    Event: { BeforeCommandExecute: 'BeforeCommandExecute' },
    setLocale: mocked.locale,
    addEvent: mocked.event.mockReturnValue({ dispose: vi.fn() }),
    createWorkbook: mocked.create.mockImplementation((snapshot: unknown) => {
      mocked.snapshot = snapshot
      return { setEditable: mocked.editable, endEditingAsync: mocked.endEditing, isCellEditing: mocked.isCellEditing, save: () => mocked.snapshot }
    }),
  },
}) }))
vi.mock('@univerjs/preset-sheets-core', () => ({ UniverSheetsCorePreset: (config: unknown) => config }))
vi.mock('../src/client/excel/parse.ts', () => ({ parseExcel: mocked.parse }))
import { UniverWorkbook } from '../src/client/excel/UniverWorkbook.tsx'
import { ExcelBody } from '../src/client/excel/excel.tsx'
import type { DocumentBodyOwner } from '../src/client/document/contract.ts'
import { TextPreview } from '../src/client/TextPreview.tsx'

afterEach(async () => { cleanup(); await Promise.resolve(); vi.clearAllMocks(); vi.restoreAllMocks() })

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

function renderTab(props: Awaited<ReturnType<typeof fixture>>) {
  const h = harness()
  h.bytes.mockResolvedValue(byteResult(props.data))
  mocked.parse.mockResolvedValue(props.preview)
  const base = h.props()
  const useTabInfo: typeof base.useTabInfo = () => {
    const info = base.useTabInfo()
    return { ...info, tab: { ...info.tab, contentId: info.tab.contentId.replace('work/notes.md', props.filePath) } }
  }
  const bindCommands = vi.mocked(base.useTabInfo().tab.actions.bindCommands)
  function Tab() {
    const [open, setOpen] = useState(true)
    return open && <>
      <button type="button" aria-label="Close tab" onClick={() => {
        const result = bindCommands.mock.calls.at(-1)?.[0].beforeClose?.() ?? true
        void Promise.resolve(result).then(saved => { if (saved) setOpen(false) })
      }}>×</button>
      <TextPreview {...base} useTabInfo={useTabInfo} useDocumentPreviews={selector => selector([{
        id: 'excel', title: () => en.title, extensions: ['xlsx'], binaryExtensions: ['xlsx'], loading: 'bytes-complete',
        autoRefresh: () => false,
      }])} renderSlot={documentSlots((_key, owner) =>
        <ExcelBody {...base} {...props} {...owner as unknown as DocumentBodyOwner}
          useTabInfo={useTabInfo} format="xlsx" loading={null} />)} />
    </>
  }
  return { ...render(<Tab />), bytes: h.bytes, bindCommands }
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

it('commits the active cell before clicking × and waits for the conditional write', async () => {
  const props = await fixture()
  const pending = Promise.withResolvers<void>()
  props.saveBytes.mockReturnValue(pending.promise)
  mocked.endEditing.mockImplementationOnce(async (confirm: boolean) => {
    expect(confirm).toBe(true)
    ;(mocked.snapshot as IWorkbookData).sheets['1']!.cellData![2]![1]!.v = 999
    return true
  })
  renderTab(props)
  fireEvent.click(await screen.findByRole('button', { name: en.edit }))
  fireEvent.click(screen.getByRole('button', { name: 'Close tab' }))
  await waitFor(() => { expect(props.saveBytes).toHaveBeenCalledOnce() })
  const [, bytes, version] = props.saveBytes.mock.calls[0] as unknown as [string, Uint8Array<ArrayBuffer>, string]
  const saved = await convertExcel(bytes, 'xlsx', EXCEL_DEFAULTS)
  expect(saved.sheets[0]!.celldata!.find(cell => cell.r === 2 && cell.c === 1)!.v!.v).toBe(999)
  expect(version).toBe('"original"')
  expect(screen.getByRole('button', { name: en.saving })).toBeDefined()
  await act(async () => { pending.resolve() })
  expect(screen.queryByRole('button', { name: 'Close tab' })).toBeNull()
})

it('joins a toolbar save when the tab is closed repeatedly during upload', async () => {
  const props = await fixture()
  const pending = Promise.withResolvers<void>()
  props.saveBytes.mockReturnValue(pending.promise)
  const { bindCommands } = renderTab(props)
  fireEvent.click(await screen.findByRole('button', { name: en.edit }))
  ;(mocked.snapshot as IWorkbookData).sheets['1']!.cellData![2]![1]!.v = 999
  fireEvent.click(screen.getByRole('button', { name: en.save }))
  await waitFor(() => { expect(props.saveBytes).toHaveBeenCalledOnce() })
  const close = screen.getByRole('button', { name: 'Close tab' })
  fireEvent.click(close)
  fireEvent.click(close)
  const beforeClose = bindCommands.mock.calls.at(-1)?.[0].beforeClose
  expect(beforeClose?.()).toBe(beforeClose?.())
  expect(mocked.endEditing).toHaveBeenCalledOnce()
  expect((props.saveBytes.mock.calls[0] as unknown as [string, Uint8Array<ArrayBuffer>, string, AbortSignal])[3].aborted).toBe(false)
  await act(async () => { pending.resolve() })
  expect(screen.queryByRole('button', { name: 'Close tab' })).toBeNull()
  expect(props.saveBytes).toHaveBeenCalledOnce()
})

it('retains an editable draft when a close is blocked by a newer workspace revision', async () => {
  const props = await fixture()
  props.saveBytes.mockRejectedValueOnce(new Error('conflict'))
  const { bytes } = renderTab(props)
  fireEvent.click(await screen.findByRole('button', { name: en.edit }))
  ;(mocked.snapshot as IWorkbookData).sheets['1']!.cellData![2]![1]!.v = 999
  fireEvent.click(screen.getByRole('button', { name: 'Close tab' }))
  expect((await screen.findByRole('alert')).textContent).toBe(en.conflict)
  expect(bytes).toHaveBeenCalledOnce()
  expect(screen.getByRole('button', { name: 'Close tab' })).toBeDefined()
  expect(mocked.editable).toHaveBeenLastCalledWith(true)
  expect((mocked.snapshot as IWorkbookData).sheets['1']!.cellData![2]![1]!.v).toBe(999)
  ;(mocked.snapshot as IWorkbookData).sheets['1']!.cellData![2]![1]!.v = 888
  fireEvent.click(screen.getByRole('button', { name: en.save }))
  await waitFor(() => { expect(props.saveBytes).toHaveBeenCalledTimes(2) })
  const [, savedBytes] = props.saveBytes.mock.calls[1] as unknown as [string, Uint8Array<ArrayBuffer>]
  const saved = await convertExcel(savedBytes, 'xlsx', EXCEL_DEFAULTS)
  expect(saved.sheets[0]!.celldata!.find(cell => cell.r === 2 && cell.c === 1)!.v!.v).toBe(888)
})

it('confirms refresh while a cell editor is still open', async () => {
  const props = await fixture()
  const confirm = vi.spyOn(window, 'confirm').mockReturnValueOnce(false).mockReturnValueOnce(true)
  mocked.isCellEditing.mockReturnValueOnce(true).mockReturnValueOnce(true)
  const { bytes, container } = renderTab(props)
  fireEvent.click(await screen.findByRole('button', { name: en.edit }))
  const refresh = container.querySelector('[data-textpreview-tool="reload"]')!
  fireEvent.click(refresh)
  expect(confirm).toHaveBeenCalledWith(en.refreshUnsavedConfirm)
  expect(bytes).toHaveBeenCalledOnce()
  expect(screen.getByRole('button', { name: en.save })).toBeDefined()
  fireEvent.click(refresh)
  expect(await screen.findByRole('button', { name: en.edit })).toBeDefined()
  expect(bytes).toHaveBeenCalledTimes(2)
  expect(props.saveBytes).not.toHaveBeenCalled()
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

it('switches the native menus between Chinese and English while retaining an editable draft', async () => {
  const props = await fixture()
  mocked.parse.mockResolvedValue(props.preview)
  const view = render(<UniverWorkbook {...props} />)
  expect(mocked.locale).toHaveBeenLastCalledWith('enUS')
  fireEvent.click(screen.getByRole('button', { name: en.edit }))
  ;(mocked.snapshot as IWorkbookData).sheets['1']!.cellData![2]![1]!.v = 999
  view.rerender(<UniverWorkbook {...props} t={makeTranslate(zh)} />)
  expect(mocked.locale).toHaveBeenLastCalledWith('zhCN')
  expect(screen.getByRole('button', { name: zh.save })).toBeDefined()
  expect(mocked.create).toHaveBeenCalledOnce()
  expect(mocked.dispose).not.toHaveBeenCalled()
  expect(mocked.editable).toHaveBeenLastCalledWith(true)
  expect((mocked.snapshot as IWorkbookData).sheets['1']!.cellData![2]![1]!.v).toBe(999)
  view.rerender(<UniverWorkbook {...props} />)
  expect(mocked.locale).toHaveBeenLastCalledWith('enUS')
  fireEvent.click(screen.getByRole('button', { name: en.save }))
  await waitFor(() => { expect(props.saveBytes).toHaveBeenCalledOnce() })
  const [, bytes] = props.saveBytes.mock.calls[0] as unknown as [string, Uint8Array<ArrayBuffer>]
  const result = await convertExcel(bytes, 'xlsx', EXCEL_DEFAULTS)
  expect(result.sheets[0]!.celldata!.find(cell => cell.r === 2 && cell.c === 1)!.v!.v).toBe(999)
})

it('aborts a pending save on forced unmount and never sends its late bytes', async () => {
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
