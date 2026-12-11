import {
  IconCloseFillRegular, IconRefreshOutlineRegular,
  LinkIconRegular, classifyLinkPath, Tooltip,
} from '@deepseek-ai/dsh-client-ui-primitives/client'
import type { TranslateNS } from '@deepseek-ai/dsh-client-ui-slots/client'
import type { UploadRow } from './useUploadQueue.ts'
import css from './UploadProgressList.module.css'

/**
 * File cards used by the workspace panel, with cancellable loading states.
 * @param props - current upload phases and per-file retry/cancellation actions.
 * @returns pending and failed uploads; completed files appear in their destination.
 */
export function UploadProgressList({ rows, retry, remove, t }: {
  rows: readonly UploadRow[]
  retry: (id: string) => void
  remove: (id: string) => void
  t: TranslateNS<'sidebarFiles'>
}) {
  rows = rows.filter(row => row.phase !== 'done')
  if (rows.length === 0) return null
  return <div className={css.list} role="group" aria-label={t('file.uploadProgress')}>
    {rows.map((row) => {
      const failed = row.phase === 'error'
      const status = failed ? row.error ?? t('file.uploadFailed')
        : row.phase === 'pending' ? t('file.uploadWaiting') : t('file.uploading')
      const percent = row.percent ?? 0
      const removeLabel = t(failed ? 'file.dismissUpload' : 'file.cancelUpload')
      return <div key={row.id} className={css.card} role="group" aria-label={row.name} data-upload-phase={row.phase}>
        <span className={css.icon}>
          {failed ? <LinkIconRegular kind={classifyLinkPath(row.name)} size={26} />
            : <span className={css.progress} role="progressbar" aria-label={t('file.uploadProgress')}
                aria-valuemin={0} aria-valuemax={100} aria-valuenow={percent} aria-valuetext={`${percent}%`}>
                <svg viewBox="0 0 36 36" aria-hidden>
                  <circle className={css.track} cx="18" cy="18" r="15" />
                  <circle className={css.fill} cx="18" cy="18" r="15" pathLength="100"
                    strokeDasharray="100" strokeDashoffset={100 - percent} />
                </svg>
                <span className={css.percent} aria-hidden>{percent}%</span>
              </span>}
        </span>
        <div className={css.detail}>
          <span className={css.name} title={row.name}>{row.name}</span>
          <Tooltip label={status} side="top">
            <span className={css.state} role={failed ? 'alert' : 'status'}>{status}</span>
          </Tooltip>
        </div>
        {failed && <Tooltip label={t('file.retryUpload')} side="top">
          <button type="button" className={css.retry} aria-label={t('file.retryUpload')}
            onClick={() => { retry(row.id) }}><IconRefreshOutlineRegular /></button>
        </Tooltip>}
        <Tooltip label={removeLabel} side="top">
          <button type="button" className={css.remove} aria-label={removeLabel}
            onClick={() => { remove(row.id) }}><IconCloseFillRegular size={12} /></button>
        </Tooltip>
      </div>
    })}
  </div>
}
