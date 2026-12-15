/** XLSX preview copies without DrawingML parts; worksheet XML and source bytes remain untouched. */
import { unzipSync, zipSync, type Unzipped } from 'fflate/browser'
import { XMLParser } from 'fast-xml-parser'
import type { ExcelUnsupportedFeature } from './model.ts'

/** A supported content change; styling and package resources remain owned by the source workbook. */
export interface XlsxCellEdit {
  sheetId: string
  row: number
  column: number
  value: string | number | boolean | null
  formula?: string | undefined
  date?: boolean | undefined
}

type EditableArchive = { workbookPath: string; workbook: XMLDocument; sheets: Map<string, { path: string; document: XMLDocument }> }

/** Owns the unpacked preview copy and its detected unsupported content. */
export class XlsxPreviewArchive {
  /** Detected workbook content that the preview does not display. */
  readonly unsupportedFeatures = new Set<ExcelUnsupportedFeature>()
  private readonly files: Unzipped
  private readonly parts = new Map<string, Uint8Array>()
  private editing: EditableArchive | undefined

  /**
   * Read an archive without modifying the borrowed source buffer.
   * @param bytes - Complete XLSX source bytes.
   * @throws When ZIP entries have ASCII case-equivalent names.
   */
  constructor(private readonly bytes: Uint8Array<ArrayBuffer>) {
    this.files = unzipSync(bytes)
    for (const [path, bytes] of Object.entries(this.files)) {
      if (path.endsWith('/')) continue
      const key = partKey(path)
      if (this.parts.has(key)) throw new Error(`Ambiguous XLSX part: ${path}`)
      this.parts.set(key, bytes)
    }
  }

  /**
   * Omit DrawingML parts before ExcelJS parses them; callers must also ignore worksheet drawing references.
   * @returns Source bytes when no parts were omitted, otherwise an uncompressed temporary ZIP.
   */
  withoutDrawings(): Uint8Array<ArrayBuffer> {
    const entries = Object.entries(this.files)
    const omitted = new Set<string>()
    for (const [path, bytes] of entries) {
      // ExcelJS also discovers unreferenced drawings in its conventional directory.
      if (/^xl\/drawings\/(?:[^/]+\.xml|_rels\/[^/]+\.xml\.rels)$/i.test(path)) omitted.add(partKey(path))
      const match = /^(.*\/)?_rels\/([^/]+)\.rels$/i.exec(path)
      if (match === null) continue
      const owner = `${match[1] ?? ''}${match[2]}`
      new XMLParser({
        removeNSPrefix: true, ignoreAttributes: false, attributeNamePrefix: '', parseAttributeValue: false,
        updateTag: (tag: string, _path, attributes: Record<string, unknown>) => {
          const type = typeof attributes.Type === 'string'
            ? attributes.Type.replace(/^http:\/\/purl\.oclc\.org\/ooxml\/officeDocument\/relationships\//, 'http://schemas.openxmlformats.org/officeDocument/2006/relationships/') : undefined
          if (tag !== 'Relationship' || attributes.TargetMode === 'External') return tag
          const drawing = type === 'http://schemas.openxmlformats.org/officeDocument/2006/relationships/drawing'
          if (!drawing && type !== 'http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet') return tag
          if (typeof attributes.Target !== 'string') throw new Error('Missing XLSX relationship target')
          const target = resolvePart(owner, attributes.Target)
          const content = this.parts.get(partKey(target))
          if (content === undefined) throw new Error(`Missing XLSX part: ${target}`)
          this.inspectContent(content)
          if (drawing) {
            omitted.add(partKey(target))
            const split = target.lastIndexOf('/')
            omitted.add(partKey(`${target.slice(0, split + 1)}_rels/${target.slice(split + 1)}.rels`))
          }
          return tag
        },
      }).parse(decodeXml(bytes))
    }
    const retained = entries.filter(([path]) => !omitted.has(partKey(path)))
    return retained.length === entries.length ? this.bytes : new Uint8Array(zipSync(Object.fromEntries(retained), { level: 0 }))
  }

  /** Respect the source workbook's request to refresh formula caches on open. */
  get fullCalculationOnLoad(): boolean {
    // Read only the package relationship and workbook, including in the parser Worker.
    const parser = new XMLParser({ removeNSPrefix: true, ignoreAttributes: false, attributeNamePrefix: '', processEntities: false })
    const relationships = this.parts.get('_rels/.rels')
    if (relationships === undefined) return false
    const entries = parser.parse(decodeXml(relationships)).Relationships?.Relationship
    const office = (Array.isArray(entries) ? entries : [entries]).find(
      entry => entry?.TargetMode !== 'External' && entry?.Type?.endsWith('/officeDocument'),
    )
    if (!office?.Target) return false
    const part = this.parts.get(partKey(resolvePart('', office.Target)))
    if (part === undefined) return false
    const calculation = parser.parse(decodeXml(part)).workbook?.calcPr
    return ['fullCalcOnLoad', 'forceFullCalc'].some(name => ['1', 'true'].includes(calculation?.[name]))
  }

  /** Reject edits which need Excel's protected-sheet or grouped-formula workflows. */
  assertEditable(sheetId: string, row: number, column: number): void {
    const sheet = this.editableArchive().sheets.get(sheetId)
    if (sheet === undefined) throw new Error('invalid')
    const protection = elements(sheet.document, 'sheetProtection')[0]
    if (protection !== undefined && !['0', 'false'].includes(protection.getAttribute('sheet') ?? '1')) throw new Error('protectedCell')
    const address = cellAddress(row, column)
    for (const formula of elements(sheet.document, 'f')) {
      if (!['shared', 'array', 'dataTable'].includes(formula.getAttribute('t') ?? '')) continue
      const owner = formula.parentElement
      if (owner?.getAttribute('r') === address || inRange(row, column, formula.getAttribute('ref'))) throw new Error('groupedFormula')
    }
  }

  /** Patch only edited worksheet cells in the original package, preserving all other part bytes. */
  writeCells(edits: readonly XlsxCellEdit[]): Uint8Array<ArrayBuffer> {
    if (edits.length === 0) return this.bytes
    const archive = this.editableArchive()
    const files = { ...this.files }
    const documents = new Map<string, XMLDocument>()
    const date1904 = ['1', 'true'].includes(elements(archive.workbook, 'workbookPr')[0]?.getAttribute('date1904') ?? '')
    for (const edit of edits) {
      this.assertEditable(edit.sheetId, edit.row, edit.column)
      const sheet = archive.sheets.get(edit.sheetId)!
      let document = documents.get(sheet.path)
      if (document === undefined) {
        document = sheet.document.cloneNode(true) as XMLDocument
        documents.set(sheet.path, document)
      }
      const sheetData = elements(document, 'sheetData')[0]
      if (sheetData === undefined) throw new Error('invalid')
      const address = cellAddress(edit.row, edit.column)
      let row = Array.from(sheetData.children).find(child => child.localName === 'row' && Number(child.getAttribute('r')) === edit.row + 1)
      if (row === undefined) {
        row = xmlElement(document, sheetData, 'row')
        row.setAttribute('r', String(edit.row + 1))
        sheetData.insertBefore(row, Array.from(sheetData.children).find(child => Number(child.getAttribute('r')) > edit.row + 1) ?? null)
      }
      let cell = Array.from(row.children).find(child => child.localName === 'c' && child.getAttribute('r') === address)
      if (cell === undefined) {
        cell = xmlElement(document, sheetData, 'c')
        cell.setAttribute('r', address)
        row.insertBefore(cell, Array.from(row.children).find(child => columnIndex(child.getAttribute('r') ?? '') > edit.column) ?? null)
      }
      for (const child of Array.from(cell.children)) if (['v', 'f', 'is'].includes(child.localName)) child.remove()
      cell.removeAttribute('t')
      if (edit.formula) {
        const formula = xmlElement(document, sheetData, 'f')
        formula.textContent = edit.formula.replace(/^=/, '')
        cell.insertBefore(formula, cell.firstChild)
      } else if (typeof edit.value === 'string') {
        cell.setAttribute('t', 'inlineStr')
        const inline = xmlElement(document, sheetData, 'is')
        const text = xmlElement(document, sheetData, 't')
        text.setAttributeNS('http://www.w3.org/XML/1998/namespace', 'xml:space', 'preserve')
        text.textContent = edit.value
        inline.append(text)
        cell.insertBefore(inline, cell.firstChild)
      } else if (edit.value !== null) {
        cell.setAttribute('t', typeof edit.value === 'boolean' ? 'b' : 'n')
        const value = xmlElement(document, sheetData, 'v')
        value.textContent = String(typeof edit.value === 'boolean' ? Number(edit.value)
          : edit.date && date1904 ? edit.value - 1462 : edit.value)
        cell.insertBefore(value, cell.firstChild)
      }
      // A newly used cell may extend the original worksheet dimension.
      const dimension = elements(document, 'dimension')[0]
      if (dimension !== undefined) {
        const [start = 'A1', end = start] = (dimension.getAttribute('ref') ?? 'A1').split(':')
        const lastRow = Math.max(edit.row, Number(end.replace(/^[A-Z]+/, '')) - 1)
        dimension.setAttribute('ref', `${start}:${cellAddress(lastRow, Math.max(edit.column, columnIndex(end)))}`)
      }
    }
    for (const [path, document] of documents) files[path] = encodeXml(document)
    const workbook = archive.workbook.cloneNode(true) as XMLDocument
    let calculation = elements(workbook, 'calcPr')[0]
    if (calculation === undefined) {
      calculation = xmlElement(workbook, workbook.documentElement, 'calcPr')
      const next = Array.from(workbook.documentElement.children).find(child => ['oleSize', 'customWorkbookViews', 'pivotCaches', 'smartTagPr', 'smartTagTypes', 'webPublishing', 'fileRecoveryPr', 'webPublishObjects', 'extLst'].includes(child.localName))
      workbook.documentElement.insertBefore(calculation, next ?? null)
    }
    calculation.setAttribute('fullCalcOnLoad', '1')
    calculation.setAttribute('forceFullCalc', '1')
    files[archive.workbookPath] = encodeXml(workbook)
    return new Uint8Array(zipSync(files))
  }

  private editableArchive(): EditableArchive {
    if (this.editing !== undefined) return this.editing
    const part = (path: string): { path: string; bytes: Uint8Array } => {
      const entry = Object.entries(this.files).find(([name]) => partKey(name) === partKey(path))
      if (entry === undefined) throw new Error(`Missing XLSX part: ${path}`)
      return { path: entry[0], bytes: entry[1] }
    }
    const relationships = (owner: string): Map<string, { type: string; target: string }> => {
      const split = owner.lastIndexOf('/')
      const path = owner === '' ? '_rels/.rels' : `${owner.slice(0, split + 1)}_rels/${owner.slice(split + 1)}.rels`
      return new Map(elements(parseXml(part(path).bytes), 'Relationship').filter(element => element.getAttribute('TargetMode') !== 'External').map(element => [element.getAttribute('Id')!, {
        type: element.getAttribute('Type')!, target: resolvePart(owner, element.getAttribute('Target')!),
      }]))
    }
    const office = [...relationships('').values()].find(value => value.type.endsWith('/officeDocument'))
    if (office === undefined) throw new Error('invalid')
    const workbookPart = part(office.target)
    const workbook = parseXml(workbookPart.bytes)
    const relations = relationships(workbookPart.path)
    const sheets = new Map<string, { path: string; document: XMLDocument }>()
    for (const sheet of elements(workbook, 'sheet')) {
      const relationshipId = Array.from(sheet.attributes).find(attribute => attribute.localName === 'id')?.value
      const relation = relationshipId === undefined ? undefined : relations.get(relationshipId)
      if (relation === undefined || !relation.type.endsWith('/worksheet')) continue
      const source = part(relation.target)
      sheets.set(sheet.getAttribute('sheetId')!, { path: source.path, document: parseXml(source.bytes) })
    }
    return this.editing = { workbookPath: workbookPart.path, workbook, sheets }
  }

  private inspectContent(bytes: Uint8Array): void {
    new XMLParser({
      removeNSPrefix: true,
      processEntities: false,
      parseTagValue: false,
      stopNodes: ['*.sheetData'],
      updateTag: (tag: string) => {
        if (tag === 'chart') this.unsupportedFeatures.add('charts')
        if (tag === 'pic' || tag === 'picture') this.unsupportedFeatures.add('images')
        if (tag === 'sp' || tag === 'grpSp' || tag === 'cxnSp') this.unsupportedFeatures.add('shapes')
        if (tag === 'conditionalFormatting') this.unsupportedFeatures.add('conditionalFormatting')
        if (tag === 'sheetData') return false
        return tag
      },
    }).parse(decodeXml(bytes))
  }
}

function elements(document: XMLDocument, localName: string): Element[] {
  return Array.from(document.getElementsByTagNameNS('*', localName))
}

function parseXml(bytes: Uint8Array): XMLDocument {
  const document = new DOMParser().parseFromString(decodeXml(bytes), 'application/xml')
  if (document.getElementsByTagName('parsererror').length > 0) throw new Error('invalid')
  return document
}

function xmlElement(document: XMLDocument, parent: Element, name: string): Element {
  return document.createElementNS(parent.namespaceURI, parent.prefix === null ? name : `${parent.prefix}:${name}`)
}

function encodeXml(document: XMLDocument): Uint8Array<ArrayBuffer> {
  return new TextEncoder().encode(new XMLSerializer().serializeToString(document))
}

function cellAddress(row: number, column: number): string {
  let name = ''
  for (let index = column + 1; index > 0; index = Math.floor((index - 1) / 26)) name = String.fromCharCode(65 + (index - 1) % 26) + name
  return `${name}${row + 1}`
}

function columnIndex(address: string): number {
  let column = 0
  for (const character of address.replace(/[0-9]/g, '')) column = column * 26 + character.charCodeAt(0) - 64
  return column - 1
}

function inRange(row: number, column: number, reference: string | null): boolean {
  if (reference === null) return false
  const [start = '', end = start] = reference.replace(/\$/g, '').split(':')
  return row >= Number(start.replace(/^[A-Z]+/, '')) - 1 && row <= Number(end.replace(/^[A-Z]+/, '')) - 1
    && column >= columnIndex(start) && column <= columnIndex(end)
}

/** OPC compares part names using ASCII case equivalence, leaving ZIP names intact. */
function partKey(path: string): string {
  return path.replace(/[A-Z]/g, character => character.toLowerCase())
}

/** Decode the mandatory XML encodings without rewriting the archived bytes. */
function decodeXml(bytes: Uint8Array): string {
  const encoding = (bytes[0] === 0xff && bytes[1] === 0xfe) || (bytes[0] === 0x3c && bytes[1] === 0)
    ? 'utf-16le'
    : (bytes[0] === 0xfe && bytes[1] === 0xff) || (bytes[0] === 0 && bytes[1] === 0x3c)
      ? 'utf-16be' : 'utf-8'
  return new TextDecoder(encoding, { fatal: true }).decode(bytes)
}

/** Resolve internal relationship targets without accepting traversal above the package root. */
function resolvePart(owner: string, target: string): string {
  const parts = target.startsWith('/') ? [] : owner.split('/').slice(0, -1)
  for (const segment of target.split('/')) {
    if (segment === '' || segment === '.') continue
    if (segment === '..') {
      if (parts.length === 0) throw new Error('XLSX relationship escapes package')
      parts.pop()
    } else parts.push(segment)
  }
  return parts.join('/')
}
