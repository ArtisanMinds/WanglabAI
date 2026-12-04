/** Adapt the existing parsed spreadsheet cells to the open-source Univer snapshot. */
import type { ICellData, IStyleData, IWorkbookData, IWorksheetData } from '@univerjs/core'
import { BooleanNumber, CellValueType, HorizontalAlign, LocaleType, VerticalAlign, WrapStrategy } from './univer-runtime.ts'
import { SSF } from 'xlsx'
import type { Cell } from '@fortune-sheet/core'
import type { ExcelPreview } from './model.ts'
import type { XlsxCellEdit } from './xlsx-archive.ts'

/** Keep the existing parser's values, styles, worksheet names and layout. */
export function univerSnapshot(preview: ExcelPreview): IWorkbookData {
  const sheets: IWorkbookData['sheets'] = {}
  for (const [order, source] of preview.sheets.entries()) {
    const id = source.id ?? String(order + 1)
    const cellData: IWorksheetData['cellData'] = {}
    for (const item of source.celldata ?? []) {
      const sourceCell = item.v
      if (sourceCell === null || typeof sourceCell !== 'object') continue
      const cell: ICellData = { s: cellStyle(sourceCell) }
      if (sourceCell.v !== undefined && sourceCell.v !== null) cell.v = sourceCell.v
      if (sourceCell.f !== undefined) cell.f = sourceCell.f
      cell.t = typeof sourceCell.v === 'number' ? CellValueType.NUMBER : typeof sourceCell.v === 'boolean' ? CellValueType.BOOLEAN : CellValueType.STRING
      ;(cellData[item.r] ??= {})[item.c] = cell
    }
    const config = source.config
    for (const border of config?.borderInfo ?? []) {
      if (border.rangeType !== 'cell') continue
      const value = border.value
      const cell = (cellData[value.row_index] ??= {})[value.col_index] ??= {}
      const style = cell.s as IStyleData | undefined ?? {}
      style.bd = {}
      for (const side of ['t', 'b', 'l', 'r'] as const) {
        const edge = value[side]
        if (edge !== undefined) style.bd[side] = { s: edge.style, cl: { rgb: edge.color } }
      }
      cell.s = style
    }
    const rowData: IWorksheetData['rowData'] = {}
    for (const [index, h] of Object.entries(config?.rowlen ?? {})) rowData[Number(index)] = { h }
    for (const index of Object.keys(config?.rowhidden ?? {})) (rowData[Number(index)] ??= {}).hd = BooleanNumber.TRUE
    const columnData: IWorksheetData['columnData'] = {}
    for (const [index, w] of Object.entries(config?.columnlen ?? {})) columnData[Number(index)] = { w }
    for (const index of Object.keys(config?.colhidden ?? {})) (columnData[Number(index)] ??= {}).hd = BooleanNumber.TRUE
    const frozen = source.frozen?.range
    sheets[id] = {
      id, name: source.name, hidden: source.hide === 1 ? BooleanNumber.TRUE : BooleanNumber.FALSE,
      rowCount: Math.max(source.row ?? 1, 100), columnCount: Math.max(source.column ?? 1, 26),
      cellData, rowData, columnData,
      defaultRowHeight: source.defaultRowHeight ?? 20, defaultColumnWidth: source.defaultColWidth ?? 73,
      showGridlines: source.showGridLines === false ? BooleanNumber.FALSE : BooleanNumber.TRUE,
      mergeData: Object.values(config?.merge ?? {}).map(merge => ({ startRow: merge.r, endRow: merge.r + merge.rs - 1, startColumn: merge.c, endColumn: merge.c + merge.cs - 1 })),
      freeze: { xSplit: (frozen?.column_focus ?? -1) + 1, ySplit: (frozen?.row_focus ?? -1) + 1,
        startColumn: (frozen?.column_focus ?? -1) + 1, startRow: (frozen?.row_focus ?? -1) + 1 },
    }
  }
  return { id: 'workbook', name: '', appVersion: '1.6.2', locale: LocaleType.EN_US, styles: {}, sheetOrder: preview.sheets.map((sheet, order) => sheet.id ?? String(order + 1)), sheets }
}

function cellStyle(cell: Cell): IStyleData {
  const style: IStyleData = {}
  if (typeof cell.ff === 'string') style.ff = cell.ff
  if (cell.fs !== undefined) style.fs = cell.fs
  if (cell.bl !== undefined) style.bl = cell.bl
  if (cell.it !== undefined) style.it = cell.it
  if (cell.un !== undefined) style.ul = { s: cell.un }
  if (cell.cl !== undefined) style.st = { s: cell.cl }
  if (cell.fc !== undefined) style.cl = { rgb: cell.fc }
  if (cell.bg !== undefined) style.bg = { rgb: cell.bg }
  if (cell.ct?.fa !== undefined) style.n = { pattern: cell.ct.fa }
  style.ht = cell.ht === 0 ? HorizontalAlign.CENTER : cell.ht === 2 ? HorizontalAlign.RIGHT : HorizontalAlign.LEFT
  style.vt = cell.vt === 1 ? VerticalAlign.TOP : cell.vt === 0 ? VerticalAlign.MIDDLE : VerticalAlign.BOTTOM
  style.tb = cell.tb === '2' ? WrapStrategy.WRAP : WrapStrategy.OVERFLOW
  if (cell.rt !== undefined) style.tr = { a: cell.rt, v: BooleanNumber.FALSE }
  if (cell.tr === '3') style.tr = { a: 0, v: BooleanNumber.TRUE }
  return style
}

/** Compare cell contents only, so recalculation cannot turn omitted features into a rewritten workbook. */
export function editedCells(source: IWorkbookData, current: IWorkbookData): XlsxCellEdit[] {
  const edits: XlsxCellEdit[] = []
  for (const sheetId of source.sheetOrder) {
    const before = source.sheets[sheetId]?.cellData ?? {}
    const after = current.sheets[sheetId]?.cellData ?? {}
    for (const row of new Set([...Object.keys(before), ...Object.keys(after)])) {
      for (const column of new Set([...Object.keys(before[Number(row)] ?? {}), ...Object.keys(after[Number(row)] ?? {})])) {
        const original = before[Number(row)]?.[Number(column)]
        const cell = after[Number(row)]?.[Number(column)]
        const formula = cell?.f || undefined
        if (formula === (original?.f || undefined) && (formula !== undefined || cellValue(cell) === cellValue(original))) continue
        const style = original?.s
        const resolved = typeof style === 'string' ? source.styles[style] : style
        edits.push({ sheetId, row: Number(row), column: Number(column), value: cellValue(cell), formula,
          date: resolved?.n?.pattern === undefined ? false : SSF.is_date(resolved.n.pattern) })
      }
    }
  }
  return edits
}

function cellValue(cell: ICellData | null | undefined): XlsxCellEdit['value'] {
  const richText = cell?.p?.body?.dataStream
  if (richText !== undefined) return richText.replace(/\r\n$/, '')
  if (cell?.v === undefined || cell.v === null) return null
  return cell.t === CellValueType.BOOLEAN ? Boolean(cell.v) : cell.v
}

/** Preserve external changes, and keep the user's draft when the same cell changed differently. */
export function assertNoCellConflicts(source: IWorkbookData, latest: IWorkbookData, edits: readonly XlsxCellEdit[]): void {
  for (const edit of edits) {
    const originalSheet = source.sheets[edit.sheetId]
    const latestSheet = latest.sheets[edit.sheetId]
    if (latestSheet === undefined || latestSheet.name !== originalSheet?.name) throw new Error('conflict')
    const original = originalSheet?.cellData?.[edit.row]?.[edit.column]
    const current = latestSheet.cellData?.[edit.row]?.[edit.column]
    const originalFormula = original?.f || undefined
    const currentFormula = current?.f || undefined
    const unchanged = currentFormula === originalFormula && (currentFormula !== undefined || cellValue(current) === cellValue(original))
    const sameEdit = currentFormula === edit.formula && (currentFormula !== undefined || cellValue(current) === edit.value)
    if (!unchanged && !sameEdit) throw new Error('conflict')
  }
}
