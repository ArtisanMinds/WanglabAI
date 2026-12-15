/** Read-only spreadsheet rendering for XLS and delimited text. */
import { useEffect, useRef, type ReactNode } from 'react'
import { Workbook } from '@fortune-sheet/react'
import { IconWarningTriangleOutlineRegular, Tooltip } from '@deepseek-ai/dsh-client-ui-primitives/client'
import fortuneCss from '@fortune-sheet/react/dist/index.css?inline'
import type { ExcelPreview } from './model.ts'
import type { LoadedExcelBodyProps } from './LazyExcelBody.tsx'
import css from './ExcelBody.module.css'

const scopedStyles = `@scope ([data-excel-preview]) { ${fortuneCss} }`

/** Display stored spreadsheet values and formulas using the read-only workbook surface.
 * @param props - Parsed workbook, current attempt, locale, and loading indicator.
 * @returns The loading indicator or the read-only workbook.
 */
export function FortuneWorkbook({ workbook, t, attempt, loading }: Pick<LoadedExcelBodyProps, 't' | 'loading'> & {
  readonly workbook: { readonly value: ExcelPreview } | undefined
  readonly attempt: number
}): ReactNode {
  const workbookRef = useRef<HTMLDivElement>(null)
  useEffect(() => {
    const element = workbookRef.current
    if (element === null || typeof ResizeObserver === 'undefined') return
    // FortuneSheet measures its canvas on window resize, but pane resizing does not emit that event.
    const observer = new ResizeObserver(() => { window.dispatchEvent(new Event('resize')) })
    observer.observe(element)
    return () => { observer.disconnect() }
  }, [workbook])
  if (workbook === undefined) return loading
  const { sheets } = workbook.value
  const hasFormulas = sheets.some(sheet => sheet.celldata?.some(cell => cell.v?.f !== undefined))
  return <>
    <style>{scopedStyles}</style>
    <div ref={workbookRef} className={`${css.workbook} ${hasFormulas ? css.withFormulaWarning : ''}`}>
      {hasFormulas && <Tooltip portal openOnClick label={t('formulaWarning')} side="bottom" delayMs={500}>
        <button type="button" className={css.formulaWarning} aria-label={t('formulaWarning')} data-excel-formula-warning>
          <IconWarningTriangleOutlineRegular size={14} />
        </button>
      </Tooltip>}
      <Workbook key={`${attempt}:${t('language')}`} data={sheets} lang={t('language')}
        allowEdit={false} showToolbar={false} showFormulaBar showSheetTabs forceCalculation={false}
        cellContextMenu={['copy']} headerContextMenu={[]} sheetTabContextMenu={[]} filterContextMenu={[]} />
    </div>
  </>
}
