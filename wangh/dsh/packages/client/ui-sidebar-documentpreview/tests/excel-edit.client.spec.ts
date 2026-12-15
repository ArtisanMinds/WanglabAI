// @vitest-environment jsdom
/** Save actual cell deltas without losing resources, external edits or independent OOXML layouts. */
import ExcelJS from 'exceljs'
import { readFile } from 'node:fs/promises'
import { resolve } from 'node:path'
import { unzipSync } from 'fflate'
import { expect, it } from 'vitest'
import { EXCEL_DEFAULTS } from '../src/defaults.ts'
import { convertExcel } from '../src/client/excel/convert.ts'
import { assertNoCellConflicts, editedCells, univerSnapshot } from '../src/client/excel/univer-model.ts'
import { XlsxPreviewArchive } from '../src/client/excel/xlsx-archive.ts'
import { excelOpcCases } from './excel-opc-fixture.ts'
import { excelXmlCases } from './excel-xml-fixture.ts'
import { excelFixture } from './excel-fixture.ts'

const snapshot = async (bytes: Uint8Array<ArrayBuffer>) => univerSnapshot(await convertExcel(bytes, 'xlsx', EXCEL_DEFAULTS))
const excelOpcFixture = async (name: string) => new Uint8Array(await readFile(resolve(process.cwd(), `packages/client/ui-sidebar-documentpreview/tests/fixtures/excel-opc/${name}.xlsx`)))
const excelXmlFixture = async (name: string) => new Uint8Array(await readFile(resolve(process.cwd(), `packages/client/ui-sidebar-documentpreview/tests/fixtures/excel-xml/${name}.xlsx`)))

it.each(excelOpcCases)('saves a value in %s while retaining every other ZIP part', async name => {
  const source = await excelOpcFixture(name)
  const original = source.slice()
  const before = unzipSync(source)
  const afterBytes = new XlsxPreviewArchive(source).writeCells([{ sheetId: '1', row: 1, column: 1, value: 84 }])
  const after = unzipSync(afterBytes)
  expect(new XlsxPreviewArchive(afterBytes).fullCalculationOnLoad).toBe(true)
  expect((await convertExcel(afterBytes, 'xlsx', EXCEL_DEFAULTS)).fullCalculationOnLoad).toBe(true)
  expect(Object.keys(after)).toEqual(Object.keys(before))
  const changed = Object.keys(before).filter(path => String(before[path]) !== String(after[path]))
  expect(changed).toHaveLength(2)
  expect(changed.every(path => /workbook|worksheets/i.test(path))).toBe(true)
  expect((await snapshot(afterBytes)).sheets['1']!.cellData![1]![1]!.v).toBe(84)
  expect(source).toEqual(original)
})

it.each(excelXmlCases)('writes literal text through %s namespaces, paths and encodings', async name => {
  const source = await excelXmlFixture(name)
  const value = ' <b>中文 & 😀</b>\n  '
  const result = new XlsxPreviewArchive(source).writeCells([{ sheetId: '1', row: 1, column: 1, value }])
  const before = unzipSync(source)
  const after = unzipSync(result)
  expect(Object.keys(before).filter(path => String(before[path]) !== String(after[path]))).toHaveLength(2)
  expect((await snapshot(result)).sheets['1']!.cellData![1]![1]!.v).toBe(value)
  expect((await snapshot(result)).sheets['1']!.cellData![1]![1]!.s).toMatchObject({ bl: 1 })
})

it('keeps AI changes to another cell in the same file when saving a local edit', async () => {
  const source = await excelOpcFixture('combined')
  const original = await snapshot(source)
  const local = structuredClone(original)
  local.sheets['1']!.cellData![1]![1]!.v = 99
  const edits = editedCells(original, local)
  const aiBytes = new XlsxPreviewArchive(source).writeCells([{ sheetId: '1', row: 2, column: 1, value: 222 }])
  const current = await snapshot(aiBytes)
  expect(() => assertNoCellConflicts(original, current, edits)).not.toThrow()
  const merged = await snapshot(new XlsxPreviewArchive(aiBytes).writeCells(edits))
  expect(merged.sheets['1']!.cellData![1]![1]!.v).toBe(99)
  expect(merged.sheets['1']!.cellData![2]![1]!.v).toBe(222)
  const before = unzipSync(aiBytes)
  const after = unzipSync(new XlsxPreviewArchive(aiBytes).writeCells(edits))
  expect(after['xl/charts/chart1.xml']).toEqual(before['xl/charts/chart1.xml'])
})

it('detects same-cell conflicts while accepting an identical edit and ignoring formula cache changes', async () => {
  const source = await snapshot(await excelFixture())
  const local = structuredClone(source)
  local.sheets['1']!.cellData![2]![1]!.v = 99
  const edits = editedCells(source, local)
  const external = structuredClone(source)
  external.sheets['1']!.cellData![2]![1]!.v = 100
  expect(() => assertNoCellConflicts(source, external, edits)).toThrow('conflict')
  external.sheets['1']!.cellData![2]![1]!.v = 99
  expect(() => assertNoCellConflicts(source, external, edits)).not.toThrow()
  const recalculated = structuredClone(source)
  recalculated.sheets['1']!.cellData![2]![3]!.v = 0.4
  expect(editedCells(source, recalculated)).toEqual([])
})

it('rejects grouped formula and protected-sheet changes before replacing source content', async () => {
  const source = await excelFixture()
  const archive = new XlsxPreviewArchive(source)
  expect(() => archive.assertEditable('2', 1, 0)).toThrow('groupedFormula')
  expect(() => archive.writeCells([{ sheetId: '2', row: 2, column: 0, value: 9 }])).toThrow('groupedFormula')
  const workbook = new ExcelJS.Workbook()
  const sheet = workbook.addWorksheet('Protected')
  sheet.getCell('A1').value = 1
  await sheet.protect('secret', {})
  const protectedArchive = new XlsxPreviewArchive(new Uint8Array(await workbook.xlsx.writeBuffer()))
  expect(() => protectedArchive.assertEditable('1', 0, 0)).toThrow('protectedCell')
})

it('round-trips edited dates in a 1904 workbook and inserts cells beyond the old dimension', async () => {
  const workbook = new ExcelJS.Workbook()
  workbook.properties.date1904 = true
  const sheet = workbook.addWorksheet('Dates')
  sheet.getCell('A1').value = new Date('2026-12-05T00:00:00Z')
  sheet.getCell('A1').numFmt = 'yyyy-mm-dd'
  const bytes = new Uint8Array(await workbook.xlsx.writeBuffer())
  const source = await snapshot(bytes)
  const current = structuredClone(source)
  const date = current.sheets['1']!.cellData![0]![0]!
  date.v = Number(date.v) + 1
  current.sheets['1']!.cellData![99] = { 25: { v: 'New cell' } }
  const result = new XlsxPreviewArchive(bytes).writeCells(editedCells(source, current))
  const read = new ExcelJS.Workbook()
  await read.xlsx.load(result.buffer)
  expect(read.getWorksheet('Dates')!.getCell('A1').value).toEqual(new Date('2026-12-06T00:00:00Z'))
  expect(read.getWorksheet('Dates')!.getCell('Z100').value).toBe('New cell')
})
