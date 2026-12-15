/** Load the spreadsheet renderer only when a supported workbook is opened. */
import { lazy, Suspense, useEffect, type ReactNode } from 'react'
import type { PropsLocale } from '@deepseek-ai/dsh-client-ui-slots/client'
import type { DocumentPreviewProps } from '../document/contract.ts'
import { excelFormat, type ExcelFormat } from './format.ts'
import type { ExcelLimits, ExcelPreview } from './model.ts'
import { hostFileOf } from '../rpc.ts'
import { LoadingIndicator } from '../LoadingIndicator.tsx'

/** Document input plus parser limits and localized copy. */
export type ExcelBodyProps = DocumentPreviewProps & PropsLocale<'sidebarExcel'> & {
  readonly limits: ExcelLimits
  readonly cache?: { last?: { address: string; data: Uint8Array<ArrayBuffer>; limits: ExcelLimits; value: ExcelPreview } }
  readBytes?: ((path: string, signal: AbortSignal) => Promise<{ data: Uint8Array<ArrayBuffer>; version: string }>) | undefined
  saveBytes?: ((path: string, bytes: Uint8Array<ArrayBuffer>, version: string, signal: AbortSignal) => Promise<void>) | undefined
}

/** Lazily loaded renderer input with the parser choice and main-bundle loading content. */
export type LoadedExcelBodyProps = ExcelBodyProps & { readonly format: ExcelFormat; readonly loading: ReactNode; readonly filePath: string }

const LoadedExcelBody = lazy(async () => ({ default: (await import('./excel.tsx')).ExcelBody }))

/**
 * Load the browser spreadsheet renderer for every registered format.
 * @param props - Pending or complete workbook content and standard document seats.
 * @returns Localized loading state or Excel preview.
 */
export function LazyExcelBody(props: ExcelBodyProps): ReactNode {
  const file = hostFileOf(props.resourceAddress)
  const format = excelFormat(file.path)
  useEffect(() => {
    if (format === 'xlsx') void import('./UniverWorkbook.tsx').catch(() => {})
  }, [format])
  const loading = <LoadingIndicator label={props.t('loading')} />
  return <Suspense fallback={loading}>
    <LoadedExcelBody {...props} format={format} filePath={file.path} loading={loading} />
  </Suspense>
}
