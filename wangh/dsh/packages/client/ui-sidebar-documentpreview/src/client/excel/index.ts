/** Excel previews use ordinary authorized file bytes without Office conversion. */
import type { Context } from '@deepseek-ai/cordis'
import type {} from '../index.ts'
import type { ExcelLimits } from '../../types.ts'
import { LazyExcelBody, type ExcelBodyProps } from './LazyExcelBody.tsx'
import { en, ja, es, fr, de, ru, pt, zh } from './locales.ts'
import { workspaceWriter } from '../document/workspace-writer.ts'

/**
 * Register the browser Excel viewer and its lifecycle-owned slot.
 * @param ctx - Preview and locale registries.
 * @param limits - Resolved parser limits.
 */
export function apply(ctx: Context, limits: ExcelLimits): void {
  const id = '@deepseek-ai/dsh-client-ui-sidebar-documentpreview/excel'
  ctx.effect(() => ctx.locale.register('sidebarExcel', { zh, en, ja, es, fr, de, ru, pt }))
  const t = ctx.locale.bind('sidebarExcel')
  ctx.effect(() => ctx.documentPreviews.register({
    id, extensions: ['csv', 'tsv'], binaryExtensions: [], priority: 'builtin',
    title: () => t('title'), loading: 'bytes-complete', wrap: false,
  }))
  ctx.effect(() => ctx.slots.inject('sidebar.right.tab.document', () => ctx.slots.register({
    name: 'sidebar.right.tab.document', key: id, locale: 'sidebarExcel', inject: () => ({ limits }),
  }, LazyExcelBody)))
  const cache: NonNullable<ExcelBodyProps['cache']> = {}
  ctx.on('connection/reset', () => { delete cache.last })
  const workbook = () => {
    const { readBytes, saveBytes } = workspaceWriter(() => t('failed'))
    return readBytes === undefined ? { limits } : { limits, readBytes, saveBytes, cache }
  }
  ctx.effect(() => ctx.slots.inject('sidebar.right.tab.document.office.spreadsheet', () => ctx.slots.register({
    name: 'sidebar.right.tab.document.office.spreadsheet', key: '@deepseek-ai/dsh-client-ui-sidebar-documentpreview/office',
    locale: 'sidebarExcel', inject: workbook,
  }, LazyExcelBody)))
}
