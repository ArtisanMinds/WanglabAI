/** Optional document previews, with source-only copying owned by CodeBlock. */
import { useEffect, useMemo, useState } from 'react'
import { MarkdownText } from './MarkdownText.tsx'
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
export function CodePreview({ code, language, label, loadingLabel, onFailure }: {
  code: string
  language: PreviewLanguage
  label: string
  loadingLabel: string
  onFailure: () => void
}) {
  const [converted, setConverted] = useState<{ source: string; markdown: string } | null>(null)
  useEffect(() => {
    if (language !== 'latex') return
    let disposed = false
    void import('./latex-preview.ts').then(({ latexPreviewMarkdown }) => {
      if (disposed) return
      setConverted({ source: code, markdown: latexPreviewMarkdown(code) })
    }).catch(() => { if (!disposed) onFailure() })
    return () => { disposed = true }
  }, [code, language, onFailure])

  // Like file previews, assistant HTML lives in an opaque frame. Static code previews
  // additionally block scripts and remote resources; opening a fence performs no requests.
  const html = useMemo(() => language === 'html'
    ? `<meta charset="utf-8"><meta http-equiv="Content-Security-Policy" content="default-src 'none'; img-src data: blob:; style-src 'unsafe-inline'; font-src data:"><style>:root{color-scheme:light dark}body{font-family:system-ui;margin:16px;overflow-wrap:anywhere}img,svg{max-width:100%;height:auto}</style>${code}`
    : '', [code, language])
  if (language === 'html') return <iframe className={css.previewFrame} title={label}
    sandbox="" referrerPolicy="no-referrer" srcDoc={html} />
  let text = code
  if (language === 'latex') {
    if (converted === null || converted.source !== code) return <div className={css.previewStatus} role="status">{loadingLabel}</div>
    text = converted.markdown
  }
  return <div className={css.previewBody}><MarkdownText text={text} /></div>
}
