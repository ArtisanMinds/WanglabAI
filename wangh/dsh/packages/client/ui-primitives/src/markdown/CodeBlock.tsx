import { Fragment, useCallback, useEffect, useMemo, useRef, useState, useSyncExternalStore } from 'react'
import type { ReactNode } from 'react'
import clsx from 'clsx'
import { writeClipboard } from '../clipboard.ts'
import { IconCheckOutline16, IconCloseOutline16, IconCopyOutline16, IconEditOutline16, IconWrapOutline16 } from '../icons/index.tsx'
import { LinkIcon } from '../LinkIcon.tsx'
import { Tooltip } from '../Tooltip.tsx'
import {
  StreamingHighlightSession, grammarLoadCount, highlightToHtml, subscribeGrammarLoaded,
} from './highlight.ts'
import type { HighlightSpan, StreamingHighlightFrame } from './highlight.ts'
import { useViewportHighlighting } from './useViewportHighlighting.ts'
import { CodePreview, codePreviewLanguage } from './CodePreview.tsx'
import css from './CodeBlock.module.css'

export interface CodeBlockProps {
  /** The source text, rendered verbatim (trailing newline trimmed for display). */
  code: string
  /** Grammar hint (markdown fence info string or a fixed caller id); unknown = plain. */
  lang?: string | undefined
  /**
   * The code is still growing (a streaming markdown fence): highlight through
   * a per-instance {@link StreamingHighlightSession}, which re-tokenizes only
   * appended text and keeps completed line groups (and DOM) untouched. The
   * caller must keep the component instance stable across growth (a
   * stream-stable React key); an unchanged streamed fence also retains that
   * tree when it settles. Cold settled callers get shiki's HTML.
   */
  streaming?: boolean | undefined
  /** Extra class merged onto the wrapper (callers position; this component draws). */
  className?: string | undefined
  /** Copy-button idle label; the owner passes localized copy (this package is cordis-free, so copy arrives via props). */
  copyLabel?: string | undefined
  /** Copy-button label during the post-copy confirmation window. */
  copiedLabel?: string | undefined
  /** Controlled when onWrapChange is supplied; otherwise a per-block default. */
  wrap?: boolean | undefined
  onWrapChange?: ((wrap: boolean) => void) | undefined
  collapsed?: boolean | undefined
  wrapLabel?: string | undefined
  unwrapLabel?: string | undefined
  expandLabel?: string | undefined
  collapseLabel?: string | undefined
  /** Persist edited source; omitted for read-only and generated-in-progress content. */
  onSave?: ((code: string) => Promise<void>) | undefined
  editLabel?: string | undefined
  saveLabel?: string | undefined
  cancelLabel?: string | undefined
  savingLabel?: string | undefined
  saveFailedLabel?: string | undefined
  /** Prefer a preview for settled document fences; copying and editing keep the source. */
  preview?: boolean | undefined
  previewLabel?: string | undefined
  sourceLabel?: string | undefined
  previewLoadingLabel?: string | undefined
  previewFailedLabel?: string | undefined
}

/**
 * The `pre` attributes shiki's HTML arm emits for the css-variables theme,
 * mirrored so the streaming arm's tree is interchangeable with the settled
 * swap (`tests/streaming-code-block.client.spec.tsx` pins the two arms'
 * parity).
 */
const SHIKI_PRE_PROPS = {
  className: 'shiki css-variables',
  style: { backgroundColor: 'var(--shiki-background)', color: 'var(--shiki-foreground)' },
  tabIndex: 0,
} as const

/** Completed-line group size; React reconciles groups while the DOM remains line-for-line identical. */
const STREAMING_LINE_GROUP_SIZE = 32

function renderLine(line: readonly HighlightSpan[], index: number): ReactNode {
  return (
    <Fragment key={index}>
      {index > 0 && '\n'}
      <span className="line">
        {line.map((span, spanIndex) => <span key={spanIndex} style={span.style}>{span.text}</span>)}
      </span>
    </Fragment>
  )
}

export function CodeBlock({
  code, lang, streaming, className, copyLabel = '复制', copiedLabel = '复制成功',
  wrap = true, onWrapChange, collapsed = false, wrapLabel = '自动换行 - 关闭', unwrapLabel = '自动换行 - 开启',
  expandLabel = '展开代码', collapseLabel = '折叠代码',
  onSave, editLabel = '编辑代码', saveLabel = '保存', cancelLabel = '取消',
  savingLabel = '保存中', saveFailedLabel = '保存失败',
  preview = false, previewLabel = '预览', sourceLabel = '源码',
  previewLoadingLabel = '正在加载预览', previewFailedLabel = '无法预览，已显示源码',
}: CodeBlockProps) {
  const [savedCode, setSavedCode] = useState<{ source: string; value: string } | null>(null)
  const displayedCode = savedCode?.source === code ? savedCode.value : code
  const trimmed = displayedCode.endsWith('\n') ? displayedCode.slice(0, -1) : displayedCode
  const [editing, setEditing] = useState(false)
  const [draft, setDraft] = useState('')
  const [saving, setSaving] = useState(false)
  const [saveError, setSaveError] = useState<string | null>(null)
  const editorRef = useRef<HTMLTextAreaElement>(null)
  const editRequest = useRef<{ source: string; save: (code: string) => Promise<void> } | null>(null)
  const savingRef = useRef(false)
  const [localWrap, setWrapped] = useState(wrap)
  const wrapped = onWrapChange === undefined ? localWrap : wrap
  const [isCollapsed, setCollapsed] = useState(collapsed)
  const previewLanguage = codePreviewLanguage(lang)
  const [showPreview, setShowPreview] = useState(preview)
  const [previewError, setPreviewError] = useState(false)
  const previewFailed = useCallback(() => { setShowPreview(false); setPreviewError(true) }, [])
  useEffect(() => { setShowPreview(preview); setPreviewError(false) }, [preview])
  // Bound synchronous document conversion; larger fences remain editable/copyable source.
  const canPreview = previewLanguage !== undefined && trimmed.length <= 128_000 && streaming !== true
  useEffect(() => { setWrapped(wrap) }, [wrap])
  useEffect(() => { setCollapsed(collapsed) }, [collapsed])
  useEffect(() => { if (editing) editorRef.current?.focus() }, [editing])
  const startEdit = (): void => {
    if (onSave === undefined || streaming === true) return
    editRequest.current = { source: code, save: onSave }
    setDraft(trimmed)
    setSaveError(null)
    setCollapsed(false)
    setEditing(true)
  }
  const cancelEdit = (): void => {
    if (savingRef.current) return
    setEditing(false)
    setSaveError(null)
    editRequest.current = null
  }
  const save = async (): Promise<void> => {
    const request = editRequest.current
    if (request === null || savingRef.current) return
    savingRef.current = true
    setSaving(true)
    setSaveError(null)
    try {
      await request.save(draft)
      setSavedCode({ source: request.source, value: `${draft}\n` })
      setEditing(false)
      editRequest.current = null
    } catch (error) {
      setSaveError(error instanceof Error ? error.message : saveFailedLabel)
    } finally {
      savingRef.current = false
      setSaving(false)
    }
  }
  const rootRef = useRef<HTMLDivElement>(null)
  const visible = useViewportHighlighting(rootRef, lang, canPreview)
  const previewVisible = canPreview && showPreview && visible && !editing && !isCollapsed
  const highlighting = visible && !previewVisible
  // Re-render when a lazy grammar finishes loading, so a fence that showed plain
  // text while its language's grammar imported picks up highlighting. The
  // snapshot value is opaque; only its change across renders drives the memo.
  const loaded = useSyncExternalStore(subscribeGrammarLoaded, grammarLoadCount, grammarLoadCount)
  // Streaming state lives in refs mutated inside the memo (the MarkdownText
  // streaming-cache pattern): the session's caches carry across chunks only
  // because the owner keys this instance stably while the fence grows.
  const sessionRef = useRef<StreamingHighlightSession | null>(null)
  const lineCacheRef = useRef<{
    code: string
    lang: string | undefined
    generation: number
    frame: StreamingHighlightFrame
    groups: ReactNode[]
    pending: ReactNode[]
    nextLine: number
    body: ReactNode
  } | null>(null)
  const settledRef = useRef(false)
  const streamedBody = useMemo(() => {
    if (!highlighting) {
      sessionRef.current = null
      lineCacheRef.current = null
      settledRef.current = false
      return undefined
    }
    if (streaming !== true) {
      const previous = lineCacheRef.current
      if (previous !== null && previous.code === trimmed && previous.lang === lang) {
        settledRef.current = true
        return previous.body
      }
      sessionRef.current = null
      lineCacheRef.current = null
      settledRef.current = true
      return undefined
    }
    if (settledRef.current) {
      sessionRef.current = null
      lineCacheRef.current = null
      settledRef.current = false
    }
    sessionRef.current ??= new StreamingHighlightSession()
    const frame = sessionRef.current.updateFrame(trimmed, lang)
    if (frame === undefined) {
      lineCacheRef.current = null
      return undefined
    }
    const previous = lineCacheRef.current
    if (previous?.frame === frame && previous.code === trimmed && previous.lang === lang) {
      return previous.body
    }
    const sameGeneration = previous?.generation === frame.generation
    const groups = sameGeneration ? [...previous.groups] : []
    let pending = sameGeneration ? [...previous.pending] : []
    let nextLine = sameGeneration ? previous.nextLine : 0
    for (const line of frame.appended) {
      pending.push(renderLine(line, nextLine))
      nextLine += 1
      if (pending.length !== STREAMING_LINE_GROUP_SIZE) continue
      const start = nextLine - pending.length
      groups.push(<Fragment key={start}>{pending}</Fragment>)
      pending = []
    }
    const tail = frame.tail.map((line, index) => renderLine(line, nextLine + index))
    const tailGroup = <Fragment key={nextLine - pending.length}>{[...pending, ...tail]}</Fragment>
    const body = <pre {...SHIKI_PRE_PROPS}><code>{groups}{tailGroup}</code></pre>
    lineCacheRef.current = {
      code: trimmed, lang, generation: frame.generation, frame, groups, pending, nextLine, body,
    }
    return body
  }, [streaming, highlighting, trimmed, lang, loaded])
  const html = useMemo(
    () => (highlighting && streaming !== true && streamedBody === undefined
      ? highlightToHtml(trimmed, lang)
      : undefined),
    [streaming, highlighting, streamedBody, trimmed, lang, loaded],
  )
  const [copied, setCopied] = useState(false)

  const onCopy = useCallback(() => {
    if (copied) return
    void writeClipboard(editing ? draft : trimmed).then((ok) => {
      if (!ok) return
      setCopied(true)
      window.setTimeout(() => { setCopied(false) }, 1000)
    })
  }, [copied, draft, editing, trimmed])

  // shiki's HTML output is a static span tree it generated from `code` (no
  // user HTML passes through), the sanctioned innerHTML consumption path per
  // shiki's own docs.
  const body = streamedBody !== undefined
    ? streamedBody
    : html === undefined
      ? (
        <pre className={css.plain}><code>{trimmed}</code></pre>
      )
      : (
        <div dangerouslySetInnerHTML={{ __html: html }} />
      )

  return (
    <div ref={rootRef} className={clsx(css.block, 'md-code-block', className)} data-code-language={lang ?? 'text'} data-wrapped={wrapped} data-collapsed={isCollapsed}>
      <div className={css.bannerWrap} data-copy-ignore>
        <div className={css.banner}>
          <button type="button" className={css.infostring} aria-expanded={!isCollapsed} disabled={editing}
            aria-label={isCollapsed ? expandLabel : collapseLabel} onClick={() => { setCollapsed(value => !value) }}>
            <LinkIcon kind="code" size={16} /><span>{lang ?? 'text'}</span>
          </button>
          <div className={css.action}>
            {canPreview && !editing && <Tooltip label={showPreview ? sourceLabel : previewLabel} side="top">
              <button type="button" className={css.previewButton} aria-label={showPreview ? sourceLabel : previewLabel}
                aria-pressed={showPreview} onClick={() => { setShowPreview(value => !value); setPreviewError(false); setCollapsed(false) }}>
                {showPreview ? sourceLabel : previewLabel}
              </button>
            </Tooltip>}
            {editing ? <>
              <Tooltip label={saving ? savingLabel : saveLabel} side="top">
                <button type="button" className={css.iconButton} aria-label={saving ? savingLabel : saveLabel}
                  disabled={saving || draft === trimmed} onClick={() => { void save() }}><IconCheckOutline16 /></button>
              </Tooltip>
              <Tooltip label={cancelLabel} side="top">
                <button type="button" className={css.iconButton} aria-label={cancelLabel} disabled={saving}
                  onClick={cancelEdit}><IconCloseOutline16 /></button>
              </Tooltip>
            </> : onSave !== undefined && streaming !== true && <Tooltip label={editLabel} side="top">
              <button type="button" className={css.iconButton} aria-label={editLabel} onClick={startEdit}><IconEditOutline16 /></button>
            </Tooltip>}
            <Tooltip label={wrapped ? unwrapLabel : wrapLabel} side="top">
              <button type="button" className={css.iconButton} aria-label={wrapped ? unwrapLabel : wrapLabel}
                aria-pressed={wrapped} onClick={() => {
                  if (onWrapChange === undefined) setWrapped(value => !value)
                  else onWrapChange(!wrapped)
                }}><IconWrapOutline16 /></button>
            </Tooltip>
            <Tooltip label={copied ? copiedLabel : copyLabel} side="top">
              <button type="button" data-copy-code="" className={css.iconButton} aria-label={copied ? copiedLabel : copyLabel} onClick={onCopy}>
                {copied ? <IconCheckOutline16 /> : <IconCopyOutline16 />}
              </button>
            </Tooltip>
          </div>
        </div>
      </div>
      {saveError !== null && <div className={css.error} role="alert" data-copy-ignore>{saveFailedLabel}: {saveError}</div>}
      {previewError && <div className={css.previewStatus} role="status" data-copy-ignore>{previewFailedLabel}</div>}
      {editing ? <textarea ref={editorRef} className={css.editor} aria-label={editLabel} value={draft}
        readOnly={saving} spellCheck={false} wrap={wrapped ? 'soft' : 'off'}
        rows={Math.min(24, Math.max(4, draft.split('\n').length))}
        onChange={event => { setDraft(event.target.value) }}
        onKeyDown={event => {
          if ((event.ctrlKey || event.metaKey) && event.key.toLowerCase() === 's') {
            event.preventDefault(); event.stopPropagation(); void save()
          } else if (event.key === 'Escape') { event.stopPropagation(); cancelEdit() }
        }} /> : <>
          <div hidden={isCollapsed || previewVisible}>{body}</div>
          {previewVisible && previewLanguage !== undefined && <div data-copy-ignore data-code-preview>
            <CodePreview code={trimmed} language={previewLanguage} label={previewLabel}
              loadingLabel={previewLoadingLabel} onFailure={previewFailed} />
          </div>}
        </>}
    </div>
  )
}
