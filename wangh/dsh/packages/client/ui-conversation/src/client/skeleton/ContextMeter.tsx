/** Composer context-occupancy meter: a ring beside the send button fed by the
 * `contextPressure` projection, with a click-open panel of the heuristic
 * `contextBreakdown` composition (system prompt, tools, conversation).
 * Renders nothing until a provider reports both pressure and a route
 * capacity. */

import { useEffect, useRef, useState } from 'react'
import type { UseProjection } from '@deepseek-ai/dsh-client-runtime/client'
// Type-only: the `contextPressure` / `contextBreakdown` projection key merges.
import type {} from '@deepseek-ai/dsh-token-meter/client'
import { Button, IconContextCompact16, IconLoadingOutline16, Modal, Tooltip } from '@deepseek-ai/dsh-client-ui-primitives'
import type { ComposerBarProps } from '../contract/slots.ts'
import { contextOccupancy, formatTokens } from '../chat/StatsLine.tsx'
import css from './ContextMeter.module.css'

/** Ring geometry: 14px viewBox, 2px stroke. */
const RADIUS = 5.5
const CIRCUMFERENCE = 2 * Math.PI * RADIUS

/**
 * Marker the localized occupancy sentence is split on, so the panel headline
 * keeps the reading in its own tone while each locale still owns the word
 * order (`45% of context used` / `上下文已用 45%`).
 */
const READING_SLOT = '\u0000'

/** Panel legend rows, in bar-segment order; each color class carries the shared swatch/segment tint. */
const ROWS = [
  { key: 'systemTokens', label: 'context.system', color: css.colorSystem },
  { key: 'toolsTokens', label: 'context.tools', color: css.colorTools },
  { key: 'messageTokens', label: 'context.messages', color: css.colorMessages },
] as const

export interface ContextMeterProps {
  useProjection: UseProjection
  /** The owning bar's locale seat, passed down as a plain prop. */
  t: ComposerBarProps['t']
  command?: ComposerBarProps['command']
  disabled?: boolean
}

export function ContextMeter({ useProjection, t, command, disabled = false }: ContextMeterProps) {
  const pressure = useProjection('contextPressure')
  const breakdown = useProjection('contextBreakdown')
  const [open, setOpen] = useState(false)
  const [confirming, setConfirming] = useState(false)
  const [compacting, setCompacting] = useState(false)
  const [error, setError] = useState(false)
  const rootRef = useRef<HTMLSpanElement | null>(null)
  const triggerRef = useRef<HTMLButtonElement | null>(null)
  const context = contextOccupancy(pressure)
  const available = context !== null

  // A model switch can temporarily remove capacity while this component stays
  // mounted. Close the now-unavailable panel instead of preserving stale UI.
  useEffect(() => {
    if (!available) setOpen(false)
    if (!available || command === undefined) {
      setConfirming(false)
      setError(false)
    }
  }, [available, command])

  // Outside click / Escape close, one document listener while open (Menu's pattern).
  useEffect(() => {
    if (!open || !available) return
    const onPointerDown = (e: PointerEvent): void => {
      if (e.target instanceof Node && rootRef.current?.contains(e.target) === true) return
      setOpen(false)
    }
    const onKeyDown = (e: KeyboardEvent): void => {
      if (e.key === 'Escape') setOpen(false)
    }
    document.addEventListener('pointerdown', onPointerDown)
    document.addEventListener('keydown', onKeyDown)
    return () => {
      document.removeEventListener('pointerdown', onPointerDown)
      document.removeEventListener('keydown', onKeyDown)
    }
  }, [available, open])

  if (context === null) return null
  const percent = context.percent
  const tone = context.usedTokens >= Math.min(220_000, context.contextWindow * 220 / 256)
    ? 'critical'
    : context.usedTokens >= Math.min(200_000, context.contextWindow * 200 / 256) ? 'warning' : 'normal'
  const reading = `${percent}%`
  const [headBefore = '', headAfter = ''] = t('context.aria', { percent: READING_SLOT })
    .split(READING_SLOT)
    .map(part => part.trim())

  // The bar's overall length stays the provider-exact percent; the heuristic
  // breakdown only proportions its colored parts. A zero-width part is dropped
  // instead of rendered: `.segment`'s min-width keeps a hairline part visible,
  // which at 0% occupancy would draw a filled bar over an empty context.
  const breakdownTotal = breakdown === undefined
    ? 0
    : breakdown.systemTokens + breakdown.toolsTokens + breakdown.messageTokens
  const parts = breakdown === undefined || breakdownTotal === 0
    ? [{ key: 'total', color: undefined, width: percent }]
    : ROWS.map(row => ({ key: row.key, color: row.color, width: percent * breakdown[row.key] / breakdownTotal }))
  const segments = parts.filter(part => part.width > 0)

  const closeConfirmation = (): void => {
    setConfirming(false)
    setError(false)
    triggerRef.current?.focus()
  }

  const compact = async (): Promise<void> => {
    if (command === undefined || !confirming || compacting || disabled) return
    setCompacting(true)
    setError(false)
    try {
      const accepted = await command('/compact')
      if (accepted) closeConfirmation()
      else setError(true)
    } catch {
      setError(true)
    } finally {
      setCompacting(false)
    }
  }

  return (
    <span ref={rootRef} className={css.root} data-tone={tone}>
      <Tooltip label={t('context.aria', { percent: reading })} side="top" delayMs={200} disabled={open}>
        <button
          ref={triggerRef}
          type="button"
          className={css.trigger}
          aria-label={t('context.aria', { percent: reading })}
          aria-haspopup="dialog"
          aria-expanded={open}
          onClick={() => { setOpen(!open) }}
        >
          <svg viewBox="0 0 14 14" width="14" height="14" aria-hidden>
            <circle className={css.track} cx="7" cy="7" r={RADIUS} />
            <circle
              className={css.fill}
              cx="7"
              cy="7"
              r={RADIUS}
              strokeDasharray={`${CIRCUMFERENCE * percent / 100} ${CIRCUMFERENCE}`}
              transform="rotate(-90 7 7)"
            />
          </svg>
        </button>
      </Tooltip>
      {open && (
        <div className={css.panel} role="dialog" aria-label={t('context.used')}>
          <div className={css.header}>
            <span className={css.heading}>
              <span className={css.headline}>{headBefore}</span>
              <span className={css.percent}>{reading}</span>
              <span className={css.headline}>{headAfter}</span>
            </span>
            {command !== undefined && (
              <Tooltip label={t('context.compact')} side="top">
                <button
                  type="button"
                  className={css.compact}
                  aria-label={t('context.compact')}
                  aria-haspopup="dialog"
                  disabled={disabled || compacting}
                  onClick={() => { setOpen(false); setError(false); setConfirming(true) }}
                >
                  <IconContextCompact16 size={16} />
                </button>
              </Tooltip>
            )}
          </div>
          <div className={css.figures}>
            {`~${formatTokens(context.usedTokens)} / ${formatTokens(context.contextWindow)}`}
          </div>
          <div className={css.lastCompaction}>
            <span>{t('context.remaining')}</span>
            <span>{`~${formatTokens(Math.max(0, context.contextWindow - context.usedTokens))}`}</span>
          </div>
          {pressure?.pressureTokens !== undefined && <div className={css.lastCompaction}>
            <span>{t('context.lastRequest')}</span>
            <span>{formatTokens(pressure.pressureTokens)}</span>
          </div>}
          <div className={css.bar}>
            {segments.map(segment => (
              <div
                key={segment.key}
                className={segment.color === undefined ? css.segment : `${css.segment} ${segment.color}`}
                style={{ width: `${segment.width}%` }}
              />
            ))}
          </div>
          {breakdown !== undefined && (
            <dl className={css.rows}>
              {ROWS.map(row => (
                <div key={row.key} className={css.row}>
                  <dt>
                    <span className={`${css.swatch} ${row.color}`} aria-hidden />
                    {t(row.label)}
                  </dt>
                  <dd>{`~${formatTokens(breakdown[row.key])}`}</dd>
                </div>
              ))}
            </dl>
          )}
          {pressure?.lastCompaction !== undefined && (
            <div className={css.lastCompaction}>
              <span>{t('context.lastCompaction')}</span>
              <span>{`~${formatTokens(pressure.lastCompaction.beforeTokens)} \u2192 ~${formatTokens(pressure.lastCompaction.afterTokens)}`}</span>
            </div>
          )}
          {pressure?.lastCompaction !== undefined && <div className={css.lastCompaction}>
            <span>{t('context.released')}</span>
            <span>{`~${formatTokens(Math.max(0, pressure.lastCompaction.beforeTokens - pressure.lastCompaction.afterTokens))}`}</span>
          </div>}
        </div>
      )}
      <Modal
        open={confirming}
        onClose={() => { if (!compacting) closeConfirmation() }}
        title={t('context.compact')}
        closeLabel={t('close')}
        description={t('context.confirm')}
        className={css.confirmationDialog ?? ''}
        contentClassName={css.confirmationContent ?? ''}
        footer={(
          <>
            <Button variant="outline" className={css.cancelButton} disabled={compacting} autoFocus onClick={closeConfirmation}>
              {t('context.cancel')}
            </Button>
            <Button
              variant="primary"
              className={css.confirmButton}
              disabled={disabled || compacting}
              icon={compacting ? <IconLoadingOutline16 size={16} /> : undefined}
              onClick={() => { void compact() }}
            >
              {t(compacting ? 'context.compacting' : 'context.confirmAction')}
            </Button>
          </>
        )}
      >
        {error ? <p className={css.error} role="alert">{t('context.failed')}</p> : undefined}
      </Modal>
    </span>
  )
}
