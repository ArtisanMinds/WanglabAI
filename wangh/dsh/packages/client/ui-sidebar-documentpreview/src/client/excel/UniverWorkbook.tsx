/** Single-user editing adapted from the local open-source Univer Sheets mount example. */
import { useCallback, useEffect, useMemo, useRef, useState, type ReactNode } from 'react'
import type { ICellData, IContextService as ContextService } from '@univerjs/core'
import { CommandType, DISABLE_AUTO_FOCUS_KEY, IContextService, LocaleType, createUniver, UniverSheetsCorePreset, enUS, zhCN } from './univer-runtime.ts'
import univerCss from '@univerjs/preset-sheets-core/lib/index.css?inline'
import { Button } from '@deepseek-ai/dsh-client-ui-primitives/client'
import type { ExcelPreview } from './model.ts'
import type { LoadedExcelBodyProps } from './LazyExcelBody.tsx'
import { assertNoCellConflicts, editedCells, univerSnapshot } from './univer-model.ts'
import { parseExcel } from './parse.ts'
import { XlsxPreviewArchive } from './xlsx-archive.ts'
import css from './ExcelBody.module.css'

type Workbook = ReturnType<ReturnType<typeof createUniver>['univerAPI']['createWorkbook']>
type Props = Pick<LoadedExcelBodyProps, 'filePath' | 'readBytes' | 'saveBytes' | 'reload' | 'limits' | 't'> & {
  data: Uint8Array<ArrayBuffer>
  preview: ExcelPreview
  beforeClose?: Extract<LoadedExcelBodyProps['content'], { kind: 'bytes' }>['beforeClose']
  onEditingChange: (editing: boolean) => void
}
const scopedStyles = `@scope ([data-univer-workbook]) { ${univerCss} }`

/** Load Univer before the file is parsed and mount it once a workbook is available.
 * @param props - Workbook data when ready, loading indicator, and editor controls.
 * @returns The loading indicator or the mounted workbook.
 */
export function PendingUniverWorkbook({ workbook, loading, ...props }: Omit<Props, 'data' | 'preview'> & {
  readonly workbook: { readonly data: Props['data']; readonly value: ExcelPreview } | undefined
  readonly loading: ReactNode
}): ReactNode {
  return workbook === undefined ? loading : <UniverWorkbook {...props} data={workbook.data} preview={workbook.value} />
}

/** Retain a local draft while AI changes the same file; merge cell deltas into its latest package. */
export function UniverWorkbook({ filePath, data, preview, readBytes, saveBytes, reload, limits, t, onEditingChange, beforeClose }: Props): ReactNode {
  const hostRef = useRef<HTMLDivElement>(null)
  const workbookRef = useRef<Workbook | null>(null)
  const apiRef = useRef<ReturnType<typeof createUniver>['univerAPI'] | null>(null)
  const contextRef = useRef<ContextService | null>(null)
  const savingRef = useRef<{ controller: AbortController; promise: Promise<boolean> } | null>(null)
  const editingRef = useRef(false)
  const activeRef = useRef(true)
  const [editing, setEditing] = useState(false)
  const [saving, setSaving] = useState(false)
  const [error, setError] = useState('')
  const [generation, setGeneration] = useState(0)
  const source = useMemo(() => univerSnapshot(preview), [preview])
  const locale = t('language') === 'zh' ? LocaleType.ZH_CN : LocaleType.EN_US
  useEffect(() => {
    const host = hostRef.current
    if (host === null) return
    const container = document.createElement('div')
    container.style.cssText = 'width:100%;height:100%'
    host.append(container)
    activeRef.current = true
    let archive: XlsxPreviewArchive | undefined
    const { univer, univerAPI } = createUniver({
      locale, locales: { [LocaleType.EN_US]: enUS, [LocaleType.ZH_CN]: zhCN },
      presets: [UniverSheetsCorePreset({
        container, header: true, toolbar: false, contextMenu: false, disableAutoFocus: true,
        // Honour Excel's recalculation flag after a save; otherwise keep available source caches.
        formula: { initialFormulaComputing: preview.fullCalculationOnLoad ? 0 : 1 },
        sheets: { enableFillHandle: false, maxAutoHeightCount: 0 },
        footer: { statisticBar: false, menus: false, zoomSlider: false, addSheetButtonConfig: { show: false } },
      })],
    })
    const workbook = univerAPI.createWorkbook(structuredClone(source))
    apiRef.current = univerAPI
    contextRef.current = univer.__getInjector().get(IContextService)
    workbook.setEditable(false)
    workbookRef.current = workbook
    // Content operations match the save adapter; structure and styling stay in the original package.
    const before = univerAPI.addEvent(univerAPI.Event.BeforeCommandExecute, event => {
      if (event.type !== CommandType.MUTATION || !event.id.startsWith('sheet.mutation.')) return
      if (event.id !== 'sheet.mutation.set-range-values') { event.cancel = true; return }
      const params = event.params as { subUnitId: string; sourceFormulaData?: unknown; cellValue: Record<number, Record<number, ICellData | null>> }
      // Formula caches are native calculation results, not user edits to protected or grouped cells.
      if (params.sourceFormulaData !== undefined) return
      for (const [row, cells] of Object.entries(params.cellValue)) for (const [column, cell] of Object.entries(cells)) {
        if (cell !== null && cell.s !== undefined && cell.v === undefined && cell.f === undefined && cell.p === undefined) {
          event.cancel = true
          return
        }
        try {
          archive ??= new XlsxPreviewArchive(data)
          archive.assertEditable(params.subUnitId, Number(row), Number(column))
        }
        catch (failure) { event.cancel = true; setError(failure instanceof Error ? failure.message : 'failed'); return }
        // Native typing and paste may carry formatting; retain the original cell formatting.
        if (cell === null) cells[Number(column)] = { v: null, f: null, p: null, si: null }
        else delete cell.s
      }
    })
    return () => {
      activeRef.current = false
      savingRef.current?.controller.abort()
      savingRef.current = null
      workbookRef.current = null
      apiRef.current = null
      contextRef.current = null
      before.dispose()
      container.remove()
      // Univer owns a React root. Dispose it after the outer React commit finishes.
      queueMicrotask(() => { univer.dispose() })
    }
  }, [data, source, generation, preview.fullCalculationOnLoad])
  useEffect(() => { apiRef.current?.setLocale(locale) }, [locale])
  const changeEditing = useCallback((value: boolean): void => {
    contextRef.current?.setContextValue(DISABLE_AUTO_FOCUS_KEY, !value)
    workbookRef.current?.setEditable(value)
    editingRef.current = value
    setEditing(value)
    onEditingChange(value)
    setError('')
  }, [onEditingChange])
  const save = useCallback((): Promise<boolean> => {
    if (savingRef.current !== null) return savingRef.current.promise
    const workbook = workbookRef.current
    if (workbook === null || saveBytes === undefined || readBytes === undefined) return Promise.resolve(false)
    const controller = new AbortController()
    setSaving(true)
    setError('')
    const promise = Promise.resolve().then(async (): Promise<boolean> => {
      try {
        controller.signal.throwIfAborted()
        await workbook.endEditingAsync(true)
        controller.signal.throwIfAborted()
        workbook.setEditable(false)
        const edits = editedCells(source, workbook.save())
        if (edits.length > 0) {
          const result = await readBytes(filePath, controller.signal)
          controller.signal.throwIfAborted()
          const latest = result.data
          const latestPreview = await parseExcel(latest, 'xlsx', limits, controller.signal)
          controller.signal.throwIfAborted()
          assertNoCellConflicts(source, univerSnapshot(latestPreview), edits)
          const bytes = new XlsxPreviewArchive(latest).writeCells(edits)
          await saveBytes(filePath, bytes, result.version, controller.signal)
        }
        if (!activeRef.current || controller.signal.aborted) return false
        changeEditing(false)
        reload?.()
        return true
      } catch (failure) {
        if (!activeRef.current || controller.signal.aborted) return false
        workbook.setEditable(true)
        setError(failure instanceof Error && ['conflict', 'groupedFormula', 'protectedCell'].includes(failure.message) ? failure.message : 'failed')
        return false
      } finally {
        if (savingRef.current?.controller === controller) savingRef.current = null
        if (activeRef.current && !controller.signal.aborted) setSaving(false)
      }
    })
    savingRef.current = { controller, promise }
    return promise
  }, [filePath, readBytes, saveBytes, limits, source, changeEditing, reload])
  useEffect(() => {
    if (beforeClose === undefined || saveBytes === undefined || readBytes === undefined) return
    const controller = new AbortController()
    beforeClose(() => savingRef.current?.promise ?? (editingRef.current ? save() : true), controller.signal, () => {
      if (!editingRef.current) return true
      if (savingRef.current !== null) return false
      const workbook = workbookRef.current
      if (workbook === null || (!workbook.isCellEditing() && editedCells(source, workbook.save()).length === 0)) return true
      return typeof window.confirm === 'function' && window.confirm(t('refreshUnsavedConfirm'))
    })
    return () => { controller.abort() }
  }, [beforeClose, readBytes, saveBytes, save, source, t])
  return <div className={css.editor} data-univer-workbook>
    <style>{scopedStyles}</style>
    {saveBytes !== undefined && readBytes !== undefined && <div className={css.editToolbar}>
      {editing ? <>
        <span className={css.editHint}>{t('editHint')}</span>
        <Button size="sm" disabled={saving} onClick={() => { changeEditing(false); setGeneration(value => value + 1) }}>{t('cancel')}</Button>
        <Button size="sm" disabled={saving} onClick={() => { void save() }}>{t(saving ? 'saving' : 'save')}</Button>
      </> : <Button size="sm" onClick={() => { changeEditing(true) }}>{t('edit')}</Button>}
    </div>}
    {error !== '' && <div className={css.notice} role="alert">{t(error === 'protectedCell' || error === 'groupedFormula' || error === 'conflict' ? error : 'failed')}</div>}
    <div ref={hostRef} className={css.univerHost} />
  </div>
}
