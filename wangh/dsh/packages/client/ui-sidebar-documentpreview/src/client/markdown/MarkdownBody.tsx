/** Markdown or verbatim source over the document owner's accumulated text. */
import { lazy, Suspense, useMemo, useState } from 'react'
import type { ReactNode } from 'react'
import { MarkdownText, Tooltip, IconEditOutlineRegular, type MarkdownLabels, type MarkdownPathImages } from '@deepseek-ai/dsh-client-ui-primitives/client'
import type { InjectFace, PropsLocale } from '@deepseek-ai/dsh-client-ui-slots/client'
import type { ObservableSnapshot } from '@deepseek-ai/dsh-client-store'
import type { DocumentPreviewProps } from '../document/contract.ts'
import { CodeBody, type CodeBodyProps } from '../code/CodeBody.tsx'
import { splitFrontmatter } from './frontmatter.ts'
import type { FrontmatterFieldsProps } from './frontmatter-fields.tsx'
import { markdownImageUrl } from './path-images.ts'
import { MarkdownOutline } from './MarkdownOutline.tsx'
import type {} from './locales.ts'
import css from './MarkdownBody.module.css'

/** Show the verbatim frontmatter when the field-list chunk cannot load. */
function FrontmatterFallback({ fallback }: FrontmatterFieldsProps): ReactNode {
  return fallback
}

const FrontmatterFields = lazy(() => import('./frontmatter-fields.tsx').then(
  module => ({ default: module.FrontmatterFields }),
  // The failed chunk only removes the field layout; the body and verbatim metadata stay usable.
  () => ({ default: FrontmatterFallback }),
))

/** Standard document inputs and this implementation's locale. */
export type MarkdownBodyProps = DocumentPreviewProps & PropsLocale<'documentMarkdown'> & InjectFace<MarkdownBodyInjected>

/** Accepted file-preview preference supplied by the settings owner. */
export interface MarkdownBodyInjected {
  saveFile?: CodeBodyProps['saveFile']
  sourceT?: CodeBodyProps['t']
  hooks: { markdownPreview: ObservableSnapshot<boolean> }
}

/**
 * Render one accumulated document; disabling previews displays its complete source.
 * EOF completes the primitive's full parse when previews are enabled.
 * A leading YAML frontmatter block renders as a field list instead of Markdown; its
 * verbatim source stands in while the field-list chunk loads or when it fails.
 * @param props - owner-loaded contents and localized primitive labels.
 * @returns Markdown content, or nothing for a non-text delivery.
 */
export function MarkdownBody(props: MarkdownBodyProps): ReactNode {
  const { content, resourceAddress, wrap, useResource, useMarkdownPreview, saveFile, sourceT, t } = props
  const [editing, setEditing] = useState<string | null>(null)
  const renderMarkdown = useMarkdownPreview(value => value)
  const absolutePath = useResource<'file'>(resourceAddress).value?.absolutePath
  const pathImages = useMemo<MarkdownPathImages>(() => ({
    resolve: value => markdownImageUrl(document.baseURI, absolutePath, value),
  }), [absolutePath])
  const copyLabel = t('code.copy')
  const copiedLabel = t('code.copied')
  const footnotes = t('footnotes')
  const codeLabel = t('codeBlock.title')
  const wrapLabel = t('codeBlock.wrap')
  const unwrapLabel = t('codeBlock.unwrap')
  const labels = useMemo<MarkdownLabels>(() => ({
    code: { copyLabel, copiedLabel, toolbarLabels: { codeLabel, wrapLabel, unwrapLabel } }, footnotes,
  }), [copyLabel, copiedLabel, footnotes, codeLabel, wrapLabel, unwrapLabel])
  const text = content.kind === 'text' ? content.text : ''
  const split = useMemo(() => splitFrontmatter(text), [text])
  if (content.kind !== 'text') return null
  if (editing === resourceAddress && saveFile && sourceT) return (
    <CodeBody {...props} t={sourceT} saveFile={saveFile} initialEditing onEditEnd={() => { setEditing(current => current === resourceAddress ? null : current) }} />
  )
  const editAction = saveFile && sourceT ? (
    <div className={css.editorTools}>
      <Tooltip label={sourceT('edit')} side="bottom">
        <button type="button" className={css.editorAction} disabled={!content.eof} aria-label={sourceT('edit')} onClick={() => { setEditing(resourceAddress) }}>
          <IconEditOutlineRegular size={14} />{sourceT('edit')}
        </button>
      </Tooltip>
    </div>
  ) : null
  if (!renderMarkdown) return (
    <div className={css.document} data-document-markdown-source>
      {editAction}
      <pre className={css.source} data-wrap={wrap}>{text}</pre>
    </div>
  )
  return (
    <div className={css.document} data-document-markdown>
      {editAction}
      {text.trim() !== '' && <MarkdownOutline source={text} t={t} />}
      {split === undefined ? null : <FrontmatterBox source={split.source} />}
      <MarkdownText text={split?.body ?? text} streaming={!content.eof} labels={labels} pathImages={pathImages} />
    </div>
  )
}

/**
 * Frame one frontmatter block and choose its field list or verbatim source.
 * @param props - YAML between the frontmatter delimiters.
 * @returns the metadata box; it collapses when the document has no content.
 */
function FrontmatterBox({ source }: { source: string }): ReactNode {
  const verbatim = <pre className={css.frontmatterSource}>{source}</pre>
  return (
    <div className={css.frontmatter} data-document-frontmatter>
      <Suspense fallback={verbatim}><FrontmatterFields source={source} fallback={verbatim} /></Suspense>
    </div>
  )
}
