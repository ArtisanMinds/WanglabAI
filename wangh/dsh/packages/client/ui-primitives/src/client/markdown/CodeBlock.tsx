import { Fragment, useCallback, useEffect, useMemo, useRef, useState, useSyncExternalStore } from 'react'
import type { CSSProperties, ReactNode, Ref } from 'react'
import clsx from 'clsx'
import { writeClipboard } from '../clipboard.ts'
import { CodeToolbar, type CodeToolbarLabels } from '../CodeToolbar.tsx'
import {
  diffFenceTokens, isDiffContent, isDiffFenceLanguage, parseDiffFence,
} from './diff-fence.ts'
import type { DiffRow } from './diff-fence.ts'
import {
  StreamingHighlightSession, grammarLoadCount, highlightToHtml, subscribeGrammarLoaded,
} from './highlight.ts'
import type { HighlightSpan, StreamingHighlightFrame } from './highlight.ts'
import { useViewportHighlighting } from './useViewportHighlighting.ts'
import css from './CodeBlock.module.css'
import { useMarkdownDelegate } from './MarkdownDelegate.tsx'
import { CodePreview, codePreviewLanguage } from './CodePreview.tsx'
import type { MarkdownLabels } from './MarkdownText.tsx'
import { Tooltip } from '../Tooltip.tsx'
import { IconEditOutlineRegular, IconCheckOutlineRegular, IconCloseOutlineRegular, IconBrowseOutlineRegular, IconCodeOutlineRegular } from '../icons/index.tsx'
import cardCss from '../CodeCard.module.css'

export interface CodeBlockProps {
  editing?: { initial?: boolean | undefined; onEnd?: (() => void) | undefined; labels: { edit: string; save: string; cancel: string; saving: string; failed: string }; save: (code: string) => Promise<void> } | undefined
  renderPreview?: { label: string; loading: string; source?: string; failed?: string; expand?: string; collapse?: string; labels: MarkdownLabels } | undefined
  /** The source text, rendered verbatim (trailing newline trimmed for display). */
  code: string
  /** Markdown already removed the separator before the closing fence. */
  fenced?: boolean
  /** Grammar hint (markdown fence info string or a fixed caller id); unknown = plain. */
  lang?: string | undefined
  /**
   * Render unified-diff rows: row colors by marker column, and each file's
   * removed and added sides tokenized with the language its header names.
   * Omitted, a `diff` or `patch` `lang` selects them; `true` or `false` forces
   * the choice for any `lang`.
   */
  diff?: boolean | undefined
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
  /** Ref for the stable source-content wrapper, for owners that use it as a scrollport. */
  contentRef?: Ref<HTMLDivElement> | undefined
  /** Show a numbered gutter without adding numbers to copied source. Defaults to false. */
  lineNumbers?: boolean | undefined
  /** Show the language and copy header; false when the caller supplies a toolbar. Defaults to true. */
  showHeader?: boolean | undefined
  /** Copy-button idle label; the owner passes localized copy (this package is cordis-free, so copy arrives via props). */
  copyLabel: string
  /** Copy-button label during the post-copy confirmation window. */
  copiedLabel: string
  /** Enable the shared card toolbar and spacing; omit for custom toolbar layouts. */
  toolbarLabels?: CodeToolbarLabels | undefined
  /** With toolbarLabels, use the owner's wrapping preference and omit the toolbar's local wrap action. */
  wrap?: boolean | undefined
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

/** Line class per row kind; context rows keep the block's default ink. */
const DIFF_ROW_CLASS: Record<DiffRow['kind'], string | undefined> = {
  add: css.diffAdd,
  del: css.diffDel,
  hunk: css.diffHunk,
  meta: css.diffMeta,
  context: css.diffContext,
}

/** One diff row: optional marker column, then the body with its token colors. */
function renderDiffRow(row: DiffRow, index: number, tokens: readonly HighlightSpan[] | undefined): ReactNode {
  const kindClass = DIFF_ROW_CLASS[row.kind]
  return (
    <Fragment key={index}>
      {index > 0 && '\n'}
      <span className={clsx('line', css.diffLine, kindClass)}>
        {isDiffContent(row)
          ? <Fragment>
            <span className={css.diffMarker}>{row.marker}</span>
            {tokens === undefined
              ? row.body
              : tokens.map((span, spanIndex) => <span key={spanIndex} style={span.style}>{span.text}</span>)}
          </Fragment>
          : row.raw}
      </span>
    </Fragment>
  )
}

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

/** Header banner for a block that has no owner toolbar: the language label and the copy action. */
function CodeBanner({ lang, copied, copyLabel, copiedLabel, onCopy }: {
  readonly lang: string | undefined
  readonly copied: boolean
  readonly copyLabel: string
  readonly copiedLabel: string
  readonly onCopy: () => void
}) {
  return (
    <div className={css.banner} data-code-block-banner>
      <div className={css.infostring} data-text-interaction-exclude="">{lang ?? ''}</div>
      <div className={css.action}>
        <button type="button" className={css.copyButton} onClick={onCopy}>
          {copied ? copiedLabel : copyLabel}
        </button>
      </div>
    </div>
  )
}

export function CodeBlock({
  code, fenced, lang, diff, streaming, className, contentRef, lineNumbers = false, showHeader = true, copyLabel, copiedLabel, toolbarLabels, wrap, editing, renderPreview,
}: CodeBlockProps) {
  const preferences = useMarkdownDelegate().codePreferences
  const [savedCode, setSavedCode] = useState<{ source: string; value: string } | null>(null)
  const displayedCode = savedCode?.source === code ? savedCode.value : code
  const editorRef = useRef<HTMLTextAreaElement>(null)
  const editRequest = useRef<{ source: string; save: (code: string) => Promise<void> } | null>(editing?.initial && !streaming ? { source: code, save: editing.save } : null)
  const savingRef = useRef(false)
  const [previewOverride, setPreviewOverride] = useState<boolean | null>(null)
  const [collapsed, setCollapsed] = useState(preferences?.collapse ?? false)
  const [draft, setDraft] = useState<string | null>(editing?.initial && !streaming ? code : null)
  const [saving, setSaving] = useState(false)
  const [saveError, setSaveError] = useState<string | null>(null)
  const [previewFailed, setPreviewFailed] = useState(false)
  const previewFailure = useCallback(() => { setPreviewFailed(true) }, [])
  const trimmed = !fenced && displayedCode.endsWith('\n') ? displayedCode.slice(0, -1) : displayedCode
  const previewLanguage = codePreviewLanguage(lang)
  const canPreview = streaming !== true && previewLanguage !== undefined && renderPreview !== undefined && trimmed.length <= 128_000
  const showPreview = (previewOverride ?? preferences?.render ?? false) && canPreview && !previewFailed
  useEffect(() => { setPreviewOverride(null); setPreviewFailed(false) }, [preferences?.render])
  useEffect(() => { setCollapsed(preferences?.collapse ?? false) }, [preferences?.collapse])
  useEffect(() => { setPreviewFailed(false) }, [code, lang])
  useEffect(() => { if (draft !== null) editorRef.current?.focus() }, [draft === null])
  const sourceLines = useMemo(() => lineNumbers
    ? (draft === null ? trimmed : draft.replace(/\r\n?/g, '\n')).split('\n')
    : undefined, [lineNumbers, draft, trimmed])
  const rootRef = useRef<HTMLDivElement>(null)
  const activated = useViewportHighlighting(rootRef, (diff ?? isDiffFenceLanguage(lang)) ? 'diff' : lang, canPreview)
  // Preview and source share one visible surface; hidden source needs no grammar work.
  const highlighting = activated && !collapsed && draft === null && !showPreview
  const diffRows = useMemo(() => ((diff ?? isDiffFenceLanguage(lang)) ? parseDiffFence(trimmed) : undefined),
    [trimmed, lang, diff])
  // Diff rows join the same viewport gate as grammar-highlighted fences, so an
  // off-screen fence paints its row colors without tokenizing the body.
  // Re-render when a lazy grammar finishes loading, so a fence that showed plain
  // text while its language's grammar imported picks up highlighting. The
  // snapshot value is opaque; only its change across renders drives the memo.
  const loaded = useSyncExternalStore(subscribeGrammarLoaded, grammarLoadCount, grammarLoadCount)
  // Each file's old and new sides are tokenized separately; a growing fence
  // re-tokenizes per chunk because that grouping has no incremental path, and
  // diffs in a fence are short enough to accept it.
  const diffTokens = useMemo(
    () => (diffRows === undefined || !highlighting ? undefined : diffFenceTokens(diffRows)),
    [diffRows, highlighting, loaded],
  )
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
    // A diff fence draws its own rows; the session's single-language stream is unused.
    if (!highlighting || diffRows !== undefined) {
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
  }, [streaming, highlighting, diffRows, trimmed, lang, loaded])
  const html = useMemo(
    () => (diffRows === undefined && highlighting && streaming !== true && streamedBody === undefined
      ? highlightToHtml(trimmed, lang)
      : undefined),
    [diffRows, streaming, highlighting, streamedBody, trimmed, lang, loaded],
  )
  const [copied, setCopied] = useState(false)
  const [localWrapped, setWrapped] = useState(true)
  const wrapped = wrap ?? preferences?.wrap ?? localWrapped
  const startEdit = (): void => {
    if (editing === undefined || streaming === true) return
    editRequest.current = { source: code, save: editing.save }
    setDraft(displayedCode); setSaveError(null); setCollapsed(false)
  }
  const cancelEdit = (): void => {
    if (savingRef.current) return
    setDraft(null); setSaveError(null); editRequest.current = null
    editing?.onEnd?.()
  }
  const save = async (): Promise<void> => {
    const request = editRequest.current
    if (draft === null || request === null || savingRef.current) return
    savingRef.current = true
    setSaving(true); setSaveError(null)
    try {
      await request.save(draft)
      setSavedCode({ source: request.source, value: draft })
      setDraft(null); setPreviewFailed(false); editRequest.current = null
      editing?.onEnd?.()
    } catch (error: unknown) {
      setSaveError(error instanceof Error ? error.message : editing?.labels.failed ?? '')
    } finally { savingRef.current = false; setSaving(false) }
  }

  const onCopy = useCallback(() => {
    if (copied) return
    /* v8 ignore next -- both arms always mount a <pre>; trimmed is the
       typed fallback if the DOM shape ever diverges. */
    const text = draft ?? trimmed
    void writeClipboard(text).then((ok) => {
      if (!ok) return
      setCopied(true)
      window.setTimeout(() => { setCopied(false) }, 1000)
    })
  }, [copied, trimmed, draft])

  // shiki's HTML output is a static span tree it generated from `code` (no
  // user HTML passes through), the sanctioned innerHTML consumption path per
  // shiki's own docs.
  const plainSource = () => sourceLines === undefined ? trimmed : sourceLines.map((line, index) => (
    <Fragment key={index}>{index > 0 && '\n'}<span className="line">{line}</span></Fragment>
  ))
  const body = diffRows !== undefined
    ? (
      <pre className={css.plain}><code>{diffRows.rows.map((row, index) => renderDiffRow(row, index, diffTokens?.get(index)))}</code></pre>
    )
    : streamedBody !== undefined
      ? streamedBody
      : html === undefined
        ? (
          <pre className={css.plain}><code>{sourceLines === undefined ? trimmed : sourceLines.map((line, index) => (
            <Fragment key={index}>{index > 0 && '\n'}<span className="line">{line}</span></Fragment>
          ))}</code></pre>
        )
        : (
          <div dangerouslySetInnerHTML={{ __html: html }} />
        )

  const editorActions = editing === undefined || streaming === true ? undefined : draft === null
    ? <Tooltip label={editing.labels.edit} side="top" portal><button type="button" className={cardCss.action}
        aria-label={editing.labels.edit} onClick={startEdit}><IconEditOutlineRegular size={14} /></button></Tooltip>
    : <><Tooltip label={editing.labels.save} side="top" portal><button type="button" className={cardCss.action}
        aria-label={editing.labels.save} disabled={saving} onClick={() => { void save() }}><IconCheckOutlineRegular size={14} /></button></Tooltip>
      <Tooltip label={editing.labels.cancel} side="top" portal><button type="button" className={cardCss.action}
        aria-label={editing.labels.cancel} disabled={saving} onClick={cancelEdit}><IconCloseOutlineRegular size={14} /></button></Tooltip></>
  const previewLabel = showPreview ? renderPreview?.source ?? renderPreview?.label : renderPreview?.label
  const previewActions = canPreview && draft === null ? <Tooltip label={previewLabel ?? ''} side="top" portal>
    <button type="button" className={cardCss.action} aria-pressed={showPreview}
      aria-label={previewLabel}
      onClick={() => { setPreviewOverride(!showPreview); setPreviewFailed(false); setCollapsed(false) }}>
      {showPreview ? <IconCodeOutlineRegular size={14} /> : <IconBrowseOutlineRegular size={14} />}
    </button>
  </Tooltip> : null

  return (
    <div ref={rootRef} className={clsx(css.block, 'md-code-block', lineNumbers && css.numbered, diffRows !== undefined && !lineNumbers && css.diffFence, toolbarLabels !== undefined && css.card, className)}
      data-code-language={lang ?? 'text'} data-wrapped={wrapped} data-collapsed={collapsed}
      data-line-numbers={lineNumbers || undefined}
      data-code-wrap={toolbarLabels === undefined ? undefined : wrapped}
      style={sourceLines === undefined ? undefined : {
        '--dsl-code-block-line-number-width': `${Math.max(2, String(sourceLines.length).length)}ch`,
      } as CSSProperties}>
      {/* These paired attributes are stable semantic hooks for owner styling and DOM tests. */}
      {showHeader && <div className={css.bannerWrap}>
        {toolbarLabels !== undefined ? <CodeToolbar
          headingAction={renderPreview === undefined ? undefined : { expanded: !collapsed, label: (collapsed ? renderPreview.expand : renderPreview.collapse) ?? lang ?? '', disabled: draft !== null, toggle: () => { setCollapsed(value => !value) } }}
          lang={lang} labels={toolbarLabels} copyLabel={copyLabel} copiedLabel={copiedLabel}
          copied={copied} wrapped={wrapped} onCopy={onCopy}
          onWrap={wrap !== undefined ? undefined : preferences === undefined ? () => { setWrapped(value => !value) } : () => { preferences.setWrap(!wrapped) }}
          extraActions={<>{previewActions}{editorActions}</>} status={saving ? editing?.labels.saving : undefined}
        /> : <CodeBanner lang={lang} copied={copied} copyLabel={copyLabel} copiedLabel={copiedLabel} onCopy={onCopy} />}
      </div>}
      {saveError !== null && <div role="alert" className={css.previewStatus}>{saveError}</div>}
      {previewFailed && <div className={css.previewStatus} role="status">{renderPreview?.failed}</div>}
      <div hidden={collapsed && draft === null} ref={contentRef} className={css.content} data-code-block-content
        onDoubleClick={editing === undefined || streaming || draft !== null || showPreview ? undefined : startEdit}>
        {draft !== null ? <div className={lineNumbers ? css.numberedEditor : undefined}>
          {lineNumbers && <pre aria-hidden="true" className={css.editorMeasure}><code>{plainSource()}</code></pre>}
          <textarea ref={editorRef} className={css.editor} aria-label={editing?.labels.edit}
          value={draft} disabled={saving} onChange={event => { setDraft(event.target.value) }} wrap={wrapped ? 'soft' : 'off'} spellCheck={false}
          rows={lineNumbers ? 1 : Math.min(24, Math.max(4, draft.split('\n').length))}
          onKeyDown={event => {
            if (event.nativeEvent.isComposing) return
            if ((event.ctrlKey || event.metaKey) && event.key.toLowerCase() === 's') { event.preventDefault(); event.stopPropagation(); void save() }
            else if (event.key === 'Escape') { event.preventDefault(); event.stopPropagation(); cancelEdit() }
          }} /></div>
          : showPreview && activated && !collapsed && previewLanguage !== undefined && renderPreview !== undefined ? <CodePreview code={trimmed} language={previewLanguage} label={renderPreview.label}
              loadingLabel={renderPreview.loading} wrap={wrapped} labels={renderPreview.labels} onFailure={previewFailure} /> : body}
      </div>
    </div>
  )
}
