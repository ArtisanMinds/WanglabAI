import { fileExtension, FileTypeIcon, fileSizeText, IconCloseFillRegular } from '@deepseek-ai/dsh-client-ui-primitives/client'
import css from './FileCard.module.css'

/** Localized strings consumed by one pending-file card. */
export interface FileCardLabels {
  /** Card body announcement, e.g. "Pending file {name}". */
  readonly label: string
  /** Remove-button label. */
  readonly remove: string
  /** Status line while the upload is in flight. */
  readonly uploading: string
  /** Status line and retry affordance after a failed upload. */
  readonly failed: string
  /** Retry-button label. */
  readonly retry: string
}

/** Upload display state resolved by the owner. */
export type FileCardState = 'uploading' | 'ready' | 'error'

/** One pending file card: type glyph, name, size or upload status, remove, retry. */
export function FileCard({
  name, bytes, state, progress, labels, onRemove, onRetry, onRestore, restoreLabel, onOpen,
}: {
  name: string
  bytes: number
  state: FileCardState
  progress?: number
  labels: FileCardLabels
  onRemove: () => void
  onRestore?: (() => void) | undefined
  restoreLabel?: string | undefined
  onRetry: () => void
  onOpen?: (() => void) | undefined
}) {
  const extension = fileExtension(name).toUpperCase().slice(0, 8)
  const meta = state === 'uploading'
    ? labels.uploading
    : state === 'error'
      ? labels.failed
      : [extension, fileSizeText(bytes)].filter(part => part !== '').join(' ')
  const retryable = state === 'error'
  const restorable = state === 'ready' && onRestore !== undefined
  return (
    <div
      className={`${css.card}${retryable ? ` ${css.failed}` : ''}${restorable ? ` ${css.pastedCard}` : ''}`}
      title={name}
    >
      <span className={css.icon}>
        {state === 'uploading'
          ? <span className={css.progressRing} role="progressbar" aria-label={labels.uploading}
              aria-valuemin={0} aria-valuemax={100} aria-valuenow={Math.round(Math.min(1, Math.max(0, progress ?? 0)) * 100)}>
              <svg viewBox="0 0 36 36" aria-hidden>
                <circle className={css.track} cx="18" cy="18" r="15" />
                <circle className={css.fill} cx="18" cy="18" r="15" pathLength="100" strokeDasharray="100"
                  strokeDashoffset={100 - Math.round(Math.min(1, Math.max(0, progress ?? 0)) * 100)} />
              </svg>
              <span aria-hidden>{Math.round(Math.min(1, Math.max(0, progress ?? 0)) * 100)}%</span>
            </span>
          : <FileTypeIcon path={name} />}
      </span>
      {retryable
        ? (
          <button type="button" className={`${css.body} ${css.retry}`} aria-label={labels.retry} onClick={onRetry}>
            <span className={css.name}>{name}</span>
            <span className={`${css.meta} ${css.metaFailed}`}>{meta}</span>
          </button>
        )
        : (
          <button type="button" className={`${css.body} ${css.retry}`} aria-label={labels.label} onClick={onOpen} disabled={onOpen === undefined}>
            <span className={css.name}>{name}</span>
            <span className={css.meta}>{meta}</span>
          </button>
        )}
      <button
        type="button"
        className={retryable ? `${css.remove} ${css.removeFailed}` : css.remove}
        aria-label={labels.remove}
        onClick={onRemove}
      >
        <IconCloseFillRegular size={12} />
      </button>
      {restorable && <button type="button" className={css.restore} onMouseDown={event => { event.preventDefault() }} onClick={onRestore}>{restoreLabel}</button>}
    </div>
  )
}
