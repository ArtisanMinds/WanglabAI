/** Optional document previews, with source-only copying owned by CodeBlock. */
import { useEffect, useMemo, useState } from 'react'
import { MarkdownText, type MarkdownLabels } from './MarkdownText.tsx'
import { cachedDocumentPreview, documentPreview } from './document-preview.ts'
import css from './CodeBlock.module.css'

type PreviewLanguage = 'latex' | 'markdown' | 'html'

/**
 * Only document formats have a preview; ordinary programming languages remain source.
 * @param lang - Markdown fence language hint.
 * @returns The preview renderer, or undefined for source-only languages.
 */
export function codePreviewLanguage(lang: string | undefined): PreviewLanguage | undefined {
  switch (lang?.toLowerCase()) {
    case 'latex': case 'tex': return 'latex'
    case 'markdown': case 'md': return 'markdown'
    case 'html': case 'svg': return 'html'
    default: return undefined
  }
}

/**
 * Settled, visible fences reuse the message renderer or an isolated HTML frame.
 * @param props - Completed source, renderer, localized labels and failure callback.
 * @returns Preview content; conversion failures request the source view.
 */
export function CodePreview({ code, language, label, loadingLabel, wrap, labels, onFailure }: {
  code: string
  language: PreviewLanguage
  label: string
  loadingLabel: string
  wrap: boolean
  labels: MarkdownLabels
  onFailure: () => void
}) {
  const [converted, setConverted] = useState<{ source: string; markdown: string } | null>(() => {
    const markdown = language === 'latex' ? cachedDocumentPreview(code) : undefined
    return markdown === undefined ? null : { source: code, markdown }
  })
  useEffect(() => {
    if (language !== 'latex') return
    const controller = new AbortController()
    void documentPreview(code, controller.signal).then(markdown => {
      if (!controller.signal.aborted) setConverted({ source: code, markdown })
    }).catch(() => { if (!controller.signal.aborted) onFailure() })
    return () => { controller.abort() }
  }, [code, language, onFailure])

  // Like file previews, assistant HTML lives in an opaque frame. Static code previews
  // additionally block scripts and remote resources; opening a fence performs no requests.
  const html = useMemo(() => language === 'html'
    ? `<meta charset="utf-8"><meta http-equiv="Content-Security-Policy" content="default-src 'none'; img-src data: blob:; style-src 'unsafe-inline'; font-src data:"><style>:root{color-scheme:light dark}body{font-family:system-ui;margin:16px;overflow-wrap:anywhere}pre{white-space:${wrap ? 'pre-wrap' : 'pre'};overflow-x:auto}img,svg{max-width:100%;height:auto}</style>${code}`
    : '', [code, language, wrap])
  if (language === 'html') return <iframe className={css.previewFrame} title={label}
    sandbox="" referrerPolicy="no-referrer" srcDoc={html} />
  let text = code
  if (language === 'latex') {
    if (converted === null || converted.source !== code) return <div className={css.previewStatus} role="status" data-code-preview-loading>{loadingLabel}</div>
    text = converted.markdown
  }
  return <div className={css.previewBody}><MarkdownText text={text} labels={labels} /></div>
}
