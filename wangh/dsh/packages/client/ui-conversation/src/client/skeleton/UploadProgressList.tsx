import {
  IconCloseFill14, IconLoadingOutline16, IconRefreshOutline16,
  LinkIcon, classifyLinkPath, Tooltip,
} from '@deepseek-ai/dsh-client-ui-primitives'
import type { TranslateNS } from '@deepseek-ai/dsh-client-ui-slots'
import type { UploadRow } from './useUploadQueue.ts'
import css from './UploadProgressList.module.css'

/**
 * File cards shared by the workspace and composer, with cancellable loading states.
 * @param props - current upload phases and per-file retry/cancellation actions.
 * @returns pending and failed uploads; completed files appear in their destination.
 */
export function UploadProgressList({ rows, retry, remove, t }: {
  rows: readonly UploadRow[]
  retry: (id: string) => void
  remove: (id: string) => void
  t: TranslateNS<'conversation'>
}) {
  rows = rows.filter(row => row.phase !== 'done')
  if (rows.length === 0) return null
  return <div className={css.list} role="group" aria-label={t('file.uploadProgress')}>
    {rows.map((row) => {
      const failed = row.phase === 'error'
      const status = failed ? row.error ?? t('file.uploadFailed')
        : row.phase === 'pending' ? t('file.uploadWaiting')
          : row.phase === 'processing' ? t('file.uploadProcessing') : t('file.uploading')
      const removeLabel = t(failed ? 'file.dismissUpload' : 'file.cancelUpload')
      return <div key={row.id} className={css.card} role="group" aria-label={row.name} data-upload-phase={row.phase}>
        <span className={css.icon} aria-hidden>
          {failed ? <LinkIcon kind={classifyLinkPath(row.name)} size={26} />
            : <IconLoadingOutline16 className={css.spinner} size={20} />}
        </span>
        <div className={css.detail}>
          <span className={css.name} title={row.name}>{row.name}</span>
          <Tooltip label={status} side="top">
            <span className={css.state} role={failed ? 'alert' : 'status'}>{status}</span>
          </Tooltip>
        </div>
        {failed && <Tooltip label={t('file.retryUpload')} side="top">
          <button type="button" className={css.retry} aria-label={t('file.retryUpload')}
            onClick={() => { retry(row.id) }}><IconRefreshOutline16 /></button>
        </Tooltip>}
        <Tooltip label={removeLabel} side="top">
          <button type="button" className={css.remove} aria-label={removeLabel}
            onClick={() => { remove(row.id) }}><IconCloseFill14 size={12} /></button>
        </Tooltip>
      </div>
    })}
  </div>
}
