import { useState } from 'react'
import type { ContextMessageNode } from '@deepseek-ai/dsh-client-runtime/client'
import { isTimeContextSource } from '@deepseek-ai/dsh-client-runtime/client'
import type { ChatViewSlotProps } from '../contract/slots.ts'
import { classifyLinkPath, DisclosureRow, IconBrowseOutline16, IconSkillOutline16, LinkIcon } from '@deepseek-ai/dsh-client-ui-primitives'
import { ReferenceIcon } from '../reference/ReferenceIcon.tsx'
import { contextBody } from './ContextBody.tsx'
import css from './ContextInjectionRow.module.css'

/** Props for the logged non-user message presentation. */
export interface ContextInjectionRowProps {
  content: ContextMessageNode['content']
  source: ContextMessageNode['source']
  /** Role and producer name projected from the durable source. */
  provenance: ContextMessageNode['provenance']
  /** Producer-declared information form; null renders the opaque body. */
  form: ContextMessageNode['form']
  /** The owning view's locale seat, passed down as a plain prop. */
  t: ChatViewSlotProps['t']
}

/** Hide package coordinates for WangH-owned runtime context while preserving foreign producers. */
function sourceLabel(label: string | null, t: ChatViewSlotProps['t']): string | null {
  if (label === '@wanglab-ai/wangh-system-prompt' || label === '@deepseek-ai/dsh-system-prompt') {
    return t('message.context.source.wangh')
  }
  return label
}

/**
 * Render logged context with the Tool calls disclosure chrome from Figma.
 *
 * The header names the role the context plays and, beside it, the producer the
 * durable source identifies, so a reader can tell an injected skill catalog
 * from a workspace instruction file or a recalled session without expanding.
 * The expanded body follows the producer-declared form; an absent or unknown
 * form renders the opaque body.
 * @param props - Durable content, its projected producer role/name and form, and the locale seat.
 * @returns A collapsed context row with a bounded, form-specific body.
 */
export function ContextInjectionRow({ content, source, provenance, form, t }: ContextInjectionRowProps) {
  const [open, setOpen] = useState(false)
  if (isTimeContextSource(source)) return null
  const skill = typeof source === 'object' && source !== null
    && 'kind' in source && source.kind === 'skill-invocation'
  const file = typeof source === 'object' && source !== null
    && 'kind' in source && source.kind === 'plugin' && 'plugin' in source && source.plugin === 'openwebui-files'
  const label = file ? null : sourceLabel(provenance.label, t)
  // Resolved rather than declared: a form whose fields are unreadable renders
  // the opaque body, and the marker must say what the row actually shows.
  const { rendered, summary, body } = contextBody(form, { content, source, t })

  return (
    <DisclosureRow
      className={css.root}
      icon={file ? <LinkIcon kind={classifyLinkPath(summary ?? '')} size={14} /> : provenance.role === 'recall'
        ? <span data-context-recall-icon><ReferenceIcon kind="session" /></span>
        : skill ? <IconSkillOutline16 size={14} /> : <IconBrowseOutline16 size={14} />}
      chevronClassName={css.chevron}
      title={t(file ? 'message.fileContext' : skill ? 'message.skillLoaded' : provenance.role === 'recall' ? 'message.contextRecall' : 'message.contextInjection')}
      collapsedContent={label === null && summary === null ? undefined : (
        /* ToolRow's separator shape: an aria-hidden dot, so the accessible name
           stays the two readable parts and the two disclosure rows expose one
           name shape. A source that names no producer drops the dot with it. */
        <>
          {label !== null && <>
            <span className={css.sep} aria-hidden />
            <span className={css.source} data-context-source>{label}</span>
          </>}
          {summary !== null && (
            <>
              <span className={css.sep} aria-hidden />
              <span className={css.summary} data-context-summary>{summary}</span>
            </>
          )}
        </>
      )}
      keepContentWhenOpen
      open={open}
      expandable
      expandOnRowClick
      onToggle={() => { setOpen(value => !value) }}
    >
      <div className={css.body} data-context-injection-body data-context-form={rendered ?? undefined}>
        {body}
      </div>
    </DisclosureRow>
  )
}
