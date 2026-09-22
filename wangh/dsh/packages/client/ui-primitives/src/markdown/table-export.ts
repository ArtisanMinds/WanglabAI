/**
 * Shared Open WebUI table export, adapted from its MarkdownTokens.svelte CSV handler.
 * Both renderers use its quoted-cell/UTF-8 BOM format; DOM cells bridge their different Markdown ASTs.
 */
import { clipboardHtml } from '../clipboard-html.ts'
import { writeClipboard } from '../clipboard.ts'

function cellText(cell: HTMLTableCellElement): string {
  const clone = cell.cloneNode(true) as HTMLTableCellElement
  for (const math of clone.querySelectorAll('[data-math-source]')) {
    math.replaceWith(math.getAttribute('data-math-source') ?? '')
  }
  for (const math of clone.querySelectorAll('.katex')) {
    math.replaceWith(math.querySelector('annotation[encoding="application/x-tex"]')?.textContent ?? '')
  }
  for (const image of clone.querySelectorAll('img')) image.replaceWith(image.alt)
  for (const br of clone.querySelectorAll('br')) br.replaceWith('\n')
  for (const chrome of clone.querySelectorAll('[data-copy-ignore], [aria-hidden="true"], svg')) chrome.remove()
  return (clone.textContent ?? '').trim()
}

/**
 * Preserve a cell as data when a spreadsheet would otherwise evaluate its text.
 * @param text - Displayed cell text; signed numeric values remain numeric.
 * @returns Spreadsheet-safe text.
 */
export function spreadsheetCell(text: string): string {
  return /^[\s\u0000-\u001f]*[=+@-]/u.test(text) && !/^[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?$/u.test(text)
    ? `'${text}` : text
}

/**
 * Serialize the current table only when the user copies or downloads it.
 * @param table - Rendered GFM table.
 * @param separator - Tab for spreadsheet paste, comma for CSV.
 * @returns Quoted, CRLF-separated rows; CSV callers add the UTF-8 BOM.
 */
export function tableDelimitedText(table: HTMLTableElement, separator: ',' | '\t'): string {
  return Array.from(table.rows, row => Array.from(row.cells, cell => {
    const value = spreadsheetCell(cellText(cell))
    return separator === ',' || /[\t"\r\n]/u.test(value) ? `"${value.replace(/"/gu, '""')}"` : value
  }).join(separator)).join('\r\n')
}

/**
 * Create Open WebUI's quoted UTF-8 CSV, including the BOM used by Windows Excel.
 * @param table - Current rendered table; cells are read only on export.
 * @returns A downloadable CSV blob.
 */
export function tableCsvBlob(table: HTMLTableElement): Blob {
  return new Blob(['\uFEFF', tableDelimitedText(table, ',')], { type: 'text/csv;charset=UTF-8' })
}

/**
 * Copy a table as formatted cells with a tab-separated plain-text alternative.
 * @param table - Current rendered table, without its action buttons.
 * @returns Whether the shared clipboard writer accepted the copy.
 */
export function copyTable(table: HTMLTableElement): Promise<boolean> {
  return writeClipboard(tableDelimitedText(table, '\t'), clipboardHtml(tableClipboardContent(table)))
}

/**
 * Make an isolated table for rich copying without spreadsheet formula evaluation.
 * @param table - Safely rendered GFM table.
 * @returns A container accepted by the shared semantic HTML copier.
 */
export function tableClipboardContent(table: HTMLTableElement): HTMLElement {
  const root = table.ownerDocument.createElement('div')
  const clone = table.cloneNode(true) as HTMLTableElement
  for (const row of Array.from(clone.rows)) {
    for (const cell of Array.from(row.cells)) {
      const text = cellText(cell)
      if (spreadsheetCell(text) !== text) cell.prepend("'")
    }
  }
  root.appendChild(clone)
  return root
}
