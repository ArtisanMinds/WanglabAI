/** Incrementally highlighted source; the document owner supplies the accumulated text and wrap preference. */
import type { ReactNode } from 'react'
import type { PropsLocale } from '@deepseek-ai/dsh-client-ui-slots/client'
import { CodeBlock, languageForPath } from '@deepseek-ai/dsh-client-ui-primitives/client'
import { parseFileAddress } from '@deepseek-ai/dsh-util-workspace-path'
import type { DocumentPreviewProps } from '../document/contract.ts'
import type {} from './locales.ts'
import css from './CodeBody.module.css'

/** Document owner props and this renderer's localized controls. */
export type CodeBodyProps = DocumentPreviewProps & PropsLocale<'sidebarCodePreview'> & {
  initialEditing?: boolean | undefined
  onEditEnd?: (() => void) | undefined
  saveFile?: ((path: string, text: string, previousText: string) => Promise<void>) | undefined
}

/** @param props - accumulated document contents and framework props. @returns one stable CodeBlock, or no body for byte contents. */
export function CodeBody({ resourceAddress, content, wrap, reload, scrollportRef, saveFile, initialEditing, onEditEnd, t }: CodeBodyProps): ReactNode {
  if (content.kind !== 'text') return null
  const file = parseFileAddress(resourceAddress)
  if (file === undefined) throw new Error(`ui-sidebar-documentpreview: not a file address "${resourceAddress}"`)
  const language = languageForPath(file.path)
  return (
    <div className={css.renderer} data-code-preview data-wrap={wrap}>
      <CodeBlock
        key={resourceAddress}
        className={css.code}
        contentRef={scrollportRef}
        code={content.text}
        lang={language}
        streaming={!content.eof}
        wrap={wrap}
        lineNumbers
        editing={!content.eof || saveFile === undefined ? undefined : {
          initial: initialEditing, onEnd: onEditEnd,
          labels: { edit: t('edit'), save: t('save'), cancel: t('cancel'), saving: t('saving'), failed: t('failed') },
          save: async text => {
            // Textareas normalize CRLF. Retain the original file's convention
            // and its exact bytes when no textual change was made.
            const normalized = text.replace(/\r\n/g, '\n')
            const source = content.text
            const saved = normalized === source.replace(/\r\n/g, '\n') ? source
              : source.includes('\r\n') && !/(^|[^\r])\n/.test(source) ? normalized.replace(/\n/g, '\r\n') : text
            await saveFile(file.path, saved, source)
            reload?.()
          },
        }}
        copyLabel={t('copy')}
        copiedLabel={t('copied')}
        toolbarLabels={{ codeLabel: t('codeBlock.title'), wrapLabel: t('codeBlock.wrap'), unwrapLabel: t('codeBlock.unwrap') }}
      />
    </div>
  )
}
