// Icon-row Turn-stat actions: a database pill labelled with the turn total
// click-opens the per-Turn usage dialog, and a clock pill labelled with the
// turn wall time click-opens the Turn-time dialog. Both sit right of the
// branch action in the tail's IconActions row, ahead of the plain clock text.

import { Fragment, type ReactNode } from 'react'
import { createPortal } from 'react-dom'
import { IconClockOutlineRegular, IconDatabaseOutlineRegular } from '@deepseek-ai/dsh-client-ui-primitives'
import type { TurnTokenUsage, TurnToolUsage } from '../contract/chat-nodes.ts'
import type { ChatViewSlotProps } from '../contract/slots.ts'
import type { TurnGenerationOptions } from '@deepseek-ai/dsh-client-ui-conversation/client'
import { formatDuration } from './StatsPills.tsx'
import { formatRunDuration, formatTokensPerSecond } from './message-chrome.ts'
import { formatCacheHitPercent, formatTokens } from './token-format.ts'
import { useStatDialog } from './stat-dialog.ts'
import css from './TurnUsagePanel.module.css'
import dialogCss from './stat-dialog.module.css'

export interface TurnUsagePanelProps {
  usage: TurnTokenUsage | undefined
  cost?: ReactNode
  options?: TurnGenerationOptions | undefined
  /** The owning view's locale seat, passed down as a plain prop. */
  t: ChatViewSlotProps['t']
}

export interface TurnTimePanelProps {
  /** Turn wall time in ms, the pill's label. */
  runMs: number
  /** Turn decode throughput, a dialog row when known. */
  tokensPerSecond?: number | undefined
  /** Turn first-step TTFT in ms, a dialog row when known. */
  ttftMs?: number | undefined
  toolUsage?: TurnToolUsage | undefined
  /** The owning view's locale seat, passed down as a plain prop. */
  t: ChatViewSlotProps['t']
}

function formatCompactCount(value: number, t: ChatViewSlotProps['t']): string {
  return t('message.turnUsage.count', { count: formatTokens(value, t) })
}



function toolLabel(name: string, t: ChatViewSlotProps['t']): string {
  switch (name.toLowerCase()) {
    case 'shell': case 'bash': case 'run_command': case 'terminal': return t('message.tool.shell')
    case 'glob': case 'list_files': return t('message.tool.findFiles')
    case 'grep': case 'search_files': return t('message.tool.searchFiles')
    case 'read_image': return t('message.tool.readImage')
    case 'image_generation': case 'generate_image': return t('message.tool.imageGeneration')
    case 'read': case 'read_file': case 'fs_read': return t('message.tool.readFile')
    case 'write': case 'write_file': case 'fs_write': return t('message.tool.writeFile')
    case 'edit': case 'str_replace_editor': case 'apply_patch': return t('message.tool.editFile')
    case 'web_search': return t('message.tool.webSearch')
    case 'web_fetch': return t('message.tool.webSearch')
    case 'web_research': return t('message.tool.professionalSearch')
    default: return name
  }
}

/**
 * Turn-usage IconActions pill with a click-open Turn-usage details dialog.
 * @param props - Turn usage buckets and locale seat.
 * @returns The trigger and, while open, its portaled dialog anchored above the trigger.
 */
export function TurnUsagePanel({ usage, options, cost, t }: TurnUsagePanelProps) {
  const { open, setOpen, rootRef, panelRef, anchorName } = useStatDialog()

  const cacheHit = usage?.cacheReadTokens === undefined
    ? null
    : formatCacheHitPercent(usage.cacheReadTokens, usage.totalTokens - usage.outputTokens, 1)
  const total = usage === undefined ? '' : formatCompactCount(usage.totalTokens, t)
  const image = options?.imageGeneration
  const label = usage === undefined || image !== undefined ? t('message.turnUsage.label') : t('message.turnUsage.consumed', { total })
  const routes = [...new Set(usage?.routes?.map(route => route.model))].join(', ') || options?.model || ''
  const efforts = [...new Set(usage?.routes?.flatMap(route => route.reasoningEffort === undefined ? [] : [route.reasoningEffort]))]
    .map(effort => effort.charAt(0).toUpperCase() + effort.slice(1)).join(', ') || options?.reasoningEffort || ''

  return (
    <span ref={rootRef} style={{ anchorName }} className={css.root}>
      <button
        type="button"
        className={css.trigger}
        aria-haspopup="dialog"
        aria-label={label}
        aria-expanded={open}
        onClick={() => { setOpen(!open) }}
      >
        <IconDatabaseOutlineRegular />
        <span className={css.label}>{label}</span>
      </button>
      {open && createPortal(
        <div
          ref={panelRef}
          className={dialogCss.panel}
          role="dialog"
          aria-label={t('message.turnUsage.title')}
          style={{ positionAnchor: anchorName }}
        >
          <div className={dialogCss.title}>
            <span className={dialogCss.titleLabel}>
              <IconDatabaseOutlineRegular />
              {t('message.turnUsage.title')}
            </span>
            {usage !== undefined && image === undefined && <span className={dialogCss.titleValue}>{formatCompactCount(usage.totalTokens, t)}</span>}
          </div>
          <div className={dialogCss.titleRule} aria-hidden />
          {usage === undefined && options === undefined ? <span>{t('message.turnUsage.unavailable')}</span> : <dl className={dialogCss.details} data-turn-usage-details>
            {routes !== '' && (
              <>
                <dt>{t('message.turnUsage.model')}</dt>
                <dd className={dialogCss.route}>{routes}</dd>
              </>
            )}
            {image !== undefined ? <>
              <dt>{t('message.turnUsage.quality')}</dt><dd>{image.resolution}</dd>
              <dt>{t('message.turnUsage.aspectRatio')}</dt><dd>{image.aspectRatio === 'auto' ? t('message.turnUsage.auto') : image.aspectRatio}</dd>
            </> : <>
            {efforts !== '' && <><dt>{t('message.turnUsage.effort')}</dt><dd>{efforts}</dd></>}
            {usage !== undefined && <>
            {cacheHit !== null && (
              <>
                <dt>{t('message.turnUsage.cacheHit')}</dt>
                <dd>{`${cacheHit}%`}</dd>
              </>
            )}
            <dt>{t('message.turnUsage.input')}</dt>
            <dd>{formatCompactCount(usage.uncachedInputTokens, t)}</dd>
            {usage.cacheReadTokens !== undefined && (
              <>
                <dt>{t('message.turnUsage.cacheRead')}</dt>
                <dd>{formatCompactCount(usage.cacheReadTokens, t)}</dd>
              </>
            )}
            <dt>{t('message.turnUsage.output')}</dt>
            <dd>
              {formatCompactCount(usage.outputTokens, t)}
              {usage.reasoningTokens !== undefined && (
                <span className={dialogCss.reasoning}>
                  {t('message.turnUsage.reasoning', { tokens: formatCompactCount(usage.reasoningTokens, t) })}
                </span>
              )}
            </dd>
            </>}
            </>}
          </dl>}
          {cost}
        </div>,
        document.body,
      )}
    </span>
  )
}

/**
 * Turn-time IconActions pill with a click-open Turn-time details dialog.
 * @param props - Turn timing facts and locale seat.
 * @returns The clock-and-duration trigger and, while open, its portaled dialog anchored above the trigger.
 */
export function TurnTimePanel({ runMs, tokensPerSecond, ttftMs, toolUsage, t }: TurnTimePanelProps) {
  const { open, setOpen, rootRef, panelRef, anchorName } = useStatDialog()
  const groupedTools = new Map<string, number>()
  for (const tool of toolUsage?.tools ?? []) {
    const label = toolLabel(tool.name, t)
    groupedTools.set(label, (groupedTools.get(label) ?? 0) + tool.calls)
  }
  return (
    <span ref={rootRef} style={{ anchorName }} className={css.root}>
      <button
        type="button"
        className={css.trigger}
        aria-haspopup="dialog"
        aria-label={t('message.ranFor', { duration: formatRunDuration(runMs, t).map(part => part.text).join('') })}
        aria-expanded={open}
        onClick={() => { setOpen(!open) }}
      >
        <IconClockOutlineRegular />
        <span className={css.label}>{t('message.ranFor', { duration: formatRunDuration(runMs, t).map(part => part.text).join('') })}</span>
      </button>
      {open && createPortal(
        <div
          ref={panelRef}
          className={dialogCss.panel}
          role="dialog"
          aria-label={t('message.turnTime.title')}
          style={{ positionAnchor: anchorName }}
        >
          <div className={dialogCss.title}>
            <span className={dialogCss.titleLabel}>
              <IconClockOutlineRegular />
              {t('message.turnTime.title')}
            </span>
          </div>
          <div className={dialogCss.titleRule} aria-hidden />
          <dl className={dialogCss.details} data-turn-time-details>
            <dt>{t('message.turnTime.duration')}</dt>
            <dd>{formatRunDuration(runMs, t).map(part => part.text).join('')}</dd>
            {tokensPerSecond !== undefined && (
              <>
                <dt>{t('message.turnTime.speed')}</dt>
                <dd>{t('message.tokensPerSecond', { tps: formatTokensPerSecond(tokensPerSecond) })}</dd>
              </>
            )}
            {ttftMs !== undefined && (
              <>
                <dt>{t('message.turnTime.ttft')}</dt>
                <dd>{formatDuration(ttftMs, t)}</dd>
              </>
            )}
            {toolUsage !== undefined && <>
              <dt>{t('message.turnTime.calls')}</dt><dd>{toolUsage.calls}</dd>
              {toolUsage.calls > 0 && <>
                <dt>{t('message.turnTime.toolDuration')}</dt><dd>{formatRunDuration(toolUsage.durationMs, t).map(part => part.text).join('')}</dd>
                {toolUsage.failed > 0 && <><dt>{t('message.turnTime.failed')}</dt><dd>{toolUsage.failed}</dd></>}
                {toolUsage.unfinished > 0 && <><dt>{t('message.turnTime.unfinished')}</dt><dd>{toolUsage.unfinished}</dd></>}
                {[...groupedTools].map(([label, calls]) => <Fragment key={label}>
                  <dt>{label}</dt><dd>{calls}</dd>
                </Fragment>)}
              </>}
            </>}
          </dl>
        </div>,
        document.body,
      )}
    </span>
  )
}
