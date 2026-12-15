/** Read-only spreadsheet surface backed by browser-parsed workbook data. */
import { lazy, Suspense, useCallback, useEffect, useState, type ReactNode } from 'react'
import { Button, IconWarningTriangleOutlineRegular } from '@deepseek-ai/dsh-client-ui-primitives/client'
import type { ExcelFormat } from './format.ts'
import type { ExcelLimits, ExcelPreview } from './model.ts'
import type { LoadedExcelBodyProps } from './LazyExcelBody.tsx'
import { parseExcel } from './parse.ts'
import css from './ExcelBody.module.css'

type State = { data: Uint8Array<ArrayBuffer>; format: ExcelFormat; limits: ExcelLimits; attempt: number } & ({ value: ExcelPreview } | { error: string })
const UniverWorkbook = lazy(async () => ({ default: (await import('./UniverWorkbook.tsx')).PendingUniverWorkbook }))
const FortuneWorkbook = lazy(async () => ({ default: (await import('./FortuneWorkbook.tsx')).FortuneWorkbook }))

/**
 * Display stored spreadsheet values and formats without editing or recalculation.
 * Keep the mounted workbook sized to its preview pane.
 * @param props - Pending or complete workbook content, limits, and locale.
 * @returns An isolated spreadsheet surface with cancellable loading.
 */
export function ExcelBody({ content, format, limits, t, loading, cache, ...document }: LoadedExcelBodyProps): ReactNode {
  const data = content.kind === 'bytes' ? content.data : undefined
  const [state, setState] = useState<State>()
  const [attempt, setAttempt] = useState(0)
  const [editing, setEditing] = useState(false)
  const { maxBytes, maxCells, timeoutMs } = limits
  const address = document.resourceAddress
  const current = state !== undefined && state.data === data && state.format === format && state.attempt === attempt
    && state.limits.maxBytes === maxBytes && state.limits.maxCells === maxCells && state.limits.timeoutMs === timeoutMs
  useEffect(() => {
    if (data === undefined || editing || current) return
    const limits = { maxBytes, maxCells, timeoutMs }
    // Always read the authorized file first. Only reuse an immutable parse, never a live workbook.
    const last = cache?.last
    if (format === 'xlsx' && attempt === 0 && last?.address === address
      && last.limits.maxBytes === maxBytes && last.limits.maxCells === maxCells && last.limits.timeoutMs === timeoutMs
      && last.data.length === data.length && data.every((byte, i) => byte === last.data[i])) {
      setState({ data, format, limits, attempt, value: last.value })
      return
    }
    const controller = new AbortController()
    void parseExcel(data, format, limits, controller.signal).then(
      (value) => {
        if (controller.signal.aborted) return
        if (format === 'xlsx' && cache !== undefined) cache.last = { address, data: data.slice(), limits, value }
        setState({ data, format, limits, attempt, value })
      },
      (error: unknown) => { if (!controller.signal.aborted) setState({ data, format, limits, attempt, error: error instanceof Error ? error.message : 'invalid' }) },
    )
    return () => { controller.abort() }
  }, [address, cache, data, format, maxBytes, maxCells, timeoutMs, attempt, editing, current])
  const retry = useCallback(() => { setAttempt(value => value + 1) }, [])
  // Mount the selected lazy renderer while the file read and parser run.
  const workbook = current || editing ? state : undefined
  if (content.kind === 'text') return <p className={css.status} role="alert">{t('invalid')}</p>
  if (workbook !== undefined && 'error' in workbook) return <div className={css.status} role="alert">
    <span>{t(workbook.error === 'tooLarge' || workbook.error === 'timeout' || workbook.error === 'encoding' ? workbook.error : 'invalid')}</span>
    <Button size="sm" onClick={retry}>{t('retry')}</Button>
  </div>
  return <section className={css.body} data-excel-preview aria-label={t('title')}>
    {workbook !== undefined && workbook.value.unsupportedFeatures.length > 0 && <div className={css.notice} role="note" data-excel-unsupported-notice>
      <IconWarningTriangleOutlineRegular size={16} />
      <span>{t('unsupportedNotice', { features: workbook.value.unsupportedFeatures.map(feature => t(feature)).join(t('featureSeparator')) })}</span>
    </div>}
    <Suspense fallback={loading}>
      {(workbook?.format ?? format) === 'xlsx'
        ? <UniverWorkbook key={document.resourceAddress} {...document} limits={limits} t={t} workbook={workbook}
          loading={loading} onEditingChange={setEditing} beforeClose={content.beforeClose} />
        : <FortuneWorkbook attempt={attempt} t={t} workbook={workbook} loading={loading} />}
    </Suspense>
  </section>
}
