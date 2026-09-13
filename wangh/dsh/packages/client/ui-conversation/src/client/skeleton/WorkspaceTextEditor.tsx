import { useEffect, useRef, useState } from 'react'
import { Compartment, EditorState, type Extension, type Text } from '@codemirror/state'
import { EditorView, keymap, lineNumbers, highlightActiveLineGutter } from '@codemirror/view'
import { defaultKeymap, history, historyKeymap, indentWithTab } from '@codemirror/commands'
import { HighlightStyle, syntaxHighlighting } from '@codemirror/language'
import { tags } from '@lezer/highlight'
import { html } from '@codemirror/lang-html'
import { javascript } from '@codemirror/lang-javascript'
import { json } from '@codemirror/lang-json'
import { markdown } from '@codemirror/lang-markdown'
import { python } from '@codemirror/lang-python'
import { IconCheckOutline16, IconCloseOutline16, IconFullscreenOutline16, IconWrapOutline16, MarkdownText, Tooltip } from '@deepseek-ai/dsh-client-ui-primitives'
import type { TranslateNS } from '@deepseek-ai/dsh-client-ui-slots'
import css from './WorkspaceTextEditor.module.css'

interface WorkspaceTextEditorProps {
  path: string
  content: string
  initialDraft?: string
  onSave?: (content: string) => Promise<void>
  onDraftChange: (content: string | null) => void
  t: TranslateNS<'conversation'>
}

function languageFor(path: string, size: number): Extension {
  if (size > 512_000) return []
  switch (path.split('.').at(-1)?.toLowerCase()) {
    case 'html': case 'htm': return html()
    case 'js': case 'jsx': case 'mjs': case 'cjs': return javascript({ jsx: true })
    case 'ts': case 'tsx': case 'mts': case 'cts': return javascript({ typescript: true, jsx: true })
    case 'json': case 'jsonc': case 'ipynb': return json()
    case 'md': case 'markdown': return markdown()
    case 'py': case 'pyw': return python()
    default: return []
  }
}

const surfaceTheme = EditorView.theme({
  '&': { height: '100%', color: 'var(--dsw-alias-label-primary)', backgroundColor: 'transparent' },
  '&.cm-focused': { outline: 'none' },
  '.cm-scroller': { overflow: 'auto', fontFamily: 'var(--ds-font-family-code)', fontSize: '12px', lineHeight: '1.65' },
  '.cm-content': { padding: '8px 0', caretColor: 'var(--dsw-alias-label-primary)' },
  '.cm-line': { padding: '0 10px' },
  '.cm-gutters': { backgroundColor: 'var(--dsw-alias-bg-base)', color: 'var(--dsw-alias-label-tertiary)', border: 'none' },
  '.cm-activeLineGutter': { backgroundColor: 'var(--dsw-alias-interactive-bg-hover)' },
  '&.cm-focused .cm-selectionBackground, .cm-selectionBackground, ::selection': { backgroundColor: 'var(--dsw-alias-interactive-bg-hover)' },
  '.cm-cursor': { borderLeftColor: 'var(--dsw-alias-label-primary)' },
})

const sourceHighlight = HighlightStyle.define([
  { tag: [tags.keyword, tags.bool, tags.atom, tags.tagName], color: 'var(--dsw-alias-syntax-keyword)' },
  { tag: [tags.controlKeyword, tags.moduleKeyword], color: 'var(--dsw-alias-syntax-control)' },
  { tag: [tags.string, tags.regexp], color: 'var(--dsw-alias-syntax-string)' },
  { tag: [tags.number, tags.integer, tags.float], color: 'var(--dsw-alias-syntax-number)' },
  { tag: tags.comment, color: 'var(--dsw-alias-syntax-comment)' },
  { tag: [tags.typeName, tags.className, tags.namespace], color: 'var(--dsw-alias-syntax-type)' },
  { tag: [tags.variableName, tags.propertyName, tags.attributeName], color: 'var(--dsw-alias-syntax-variable)' },
  { tag: [tags.function(tags.variableName), tags.function(tags.propertyName)], color: 'var(--dsw-alias-syntax-function)' },
  { tag: tags.heading, color: 'var(--dsw-alias-syntax-keyword)', fontWeight: 'bold' },
  { tag: tags.emphasis, fontStyle: 'italic' },
  { tag: tags.strong, fontWeight: 'bold' },
  { tag: tags.strikethrough, textDecoration: 'line-through' },
  { tag: [tags.link, tags.url], color: 'var(--dsw-alias-syntax-keyword)', textDecoration: 'underline' },
  { tag: tags.invalid, color: 'var(--dsw-alias-state-error-primary)' },
])

/**
 * Direct editor adapted from DSH-better-sidebar; document edits stay inside CodeMirror.
 * @param props - file contents, draft preservation, scoped save callback, and locale.
 * @returns editor with source/preview modes, wrapping, and save state.
 */
export function WorkspaceTextEditor({ path, content, initialDraft, onSave, onDraftChange, t }: WorkspaceTextEditorProps) {
  const markdownFile = /\.(md|markdown|mdown|mkd|rst)$/iu.test(path)
  const htmlFile = /\.html?$/iu.test(path)
  const previewable = markdownFile || htmlFile
  const [source, setSource] = useState(!previewable || initialDraft !== undefined)
  const [editorRequested, setEditorRequested] = useState(!previewable || initialDraft !== undefined)
  const [wrap, setWrap] = useState(true)
  const [dirty, setDirty] = useState(initialDraft !== undefined && initialDraft !== content)
  const [saving, setSaving] = useState(false)
  const [saved, setSaved] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [preview, setPreview] = useState(initialDraft ?? content)
  const hostRef = useRef<HTMLDivElement>(null)
  const rootRef = useRef<HTMLDivElement>(null)
  const viewRef = useRef<EditorView | null>(null)
  const baselineRef = useRef<Text | null>(null)
  const savingRef = useRef(false)
  const initialDraftRef = useRef(initialDraft)
  const wrapCompartment = useRef(new Compartment())
  const propsRef = useRef({ content, onSave, onDraftChange, t })
  propsRef.current = { content, onSave, onDraftChange, t }

  const save = async (): Promise<void> => {
    const view = viewRef.current
    const write = propsRef.current.onSave
    if (view === null || write === undefined || savingRef.current || view.state.doc.eq(baselineRef.current!)) return
    const document = view.state.doc
    savingRef.current = true
    setSaving(true)
    setError(null)
    try {
      const value = document.toString()
      await write(value)
      if (viewRef.current !== view) return
      baselineRef.current = document
      setDirty(!view.state.doc.eq(document))
      propsRef.current.onDraftChange(view.state.doc.eq(document) ? null : view.state.doc.toString())
      setSaved(true)
    } catch (reason) {
      if (viewRef.current === view) setError(reason instanceof Error ? reason.message : String(reason))
    } finally {
      savingRef.current = false
      if (viewRef.current === view) setSaving(false)
    }
  }
  const saveRef = useRef(save)
  saveRef.current = save

  const cancel = (): void => {
    if (savingRef.current) return
    const restored = propsRef.current.content
    const view = viewRef.current
    initialDraftRef.current = undefined
    if (view !== null) {
      baselineRef.current = EditorState.create({ doc: restored }).doc
      view.dispatch({ changes: { from: 0, to: view.state.doc.length, insert: restored } })
      view.focus()
    }
    setPreview(restored)
    setDirty(false)
    setSaved(false)
    setError(null)
    propsRef.current.onDraftChange(null)
  }

  useEffect(() => {
    if (!editorRequested || hostRef.current === null) return
    baselineRef.current = EditorState.create({ doc: content }).doc
    const view = new EditorView({
      parent: hostRef.current,
      state: EditorState.create({
        doc: initialDraftRef.current ?? content,
        extensions: [
          lineNumbers(), highlightActiveLineGutter(), history(),
          EditorState.tabSize.of(2), EditorState.readOnly.of(onSave === undefined),
          EditorView.contentAttributes.of({ 'aria-label': t('file.edit'), spellcheck: 'false' }),
          wrapCompartment.current.of(EditorView.lineWrapping), surfaceTheme,
          syntaxHighlighting(sourceHighlight), languageFor(path, content.length),
          keymap.of([{ key: 'Mod-s', preventDefault: true, run: () => { void saveRef.current(); return true } },
            indentWithTab, ...defaultKeymap, ...historyKeymap]),
          EditorView.updateListener.of(update => {
            if (!update.docChanged) return
            setDirty(!update.state.doc.eq(baselineRef.current!))
            setSaved(false)
          }),
        ],
      }),
    })
    viewRef.current = view
    return () => {
      propsRef.current.onDraftChange(view.state.doc.eq(baselineRef.current!) ? null : view.state.doc.toString())
      viewRef.current = null
      view.destroy()
    }
  }, [path, editorRequested])

  useEffect(() => {
    const view = viewRef.current
    if (view === null) { setPreview(initialDraftRef.current ?? content); return }
    const clean = view.state.doc.eq(baselineRef.current!)
    const baseline = EditorState.create({ doc: content }).doc
    if (baseline.eq(baselineRef.current!)) return
    if (clean) {
      baselineRef.current = baseline
      view.dispatch({ changes: { from: 0, to: view.state.doc.length, insert: content } })
      setPreview(content)
    }
  }, [content])

  useEffect(() => {
    viewRef.current?.dispatch({ effects: wrapCompartment.current.reconfigure(wrap ? EditorView.lineWrapping : []) })
  }, [wrap])

  useEffect(() => {
    const beforeUnload = (event: BeforeUnloadEvent): void => {
      const view = viewRef.current
      if (view !== null && !view.state.doc.eq(baselineRef.current!)) {
        event.preventDefault()
        event.returnValue = ''
      }
    }
    window.addEventListener('beforeunload', beforeUnload)
    return () => { window.removeEventListener('beforeunload', beforeUnload) }
  }, [])

  const selectMode = (nextSource: boolean): void => {
    if (!nextSource) setPreview(viewRef.current?.state.doc.toString() ?? content)
    if (nextSource) setEditorRequested(true)
    setSource(nextSource)
    if (nextSource) requestAnimationFrame(() => { viewRef.current?.requestMeasure() })
  }
  const codeLabels = { copyLabel: t('copy'), copiedLabel: t('copied'), wrapLabel: t('code.wrap'),
    unwrapLabel: t('code.unwrap'), expandLabel: t('code.expand'), collapseLabel: t('code.collapse') }

  return <div className={css.root} ref={rootRef} data-workspace-text-editor>
    <div className={css.toolbar}>
      {previewable && <div className={css.tabs} role="tablist">
        <button type="button" role="tab" aria-selected={!source} onClick={() => { selectMode(false) }}>{t('file.preview')}</button>
        <button type="button" role="tab" aria-selected={source} onClick={() => { selectMode(true) }}>{t('file.source')}</button>
      </div>}
      <span className={css.status} role="status">{saving ? t('file.saving') : dirty ? t('file.unsaved') : saved ? t('file.saved') : ''}</span>
      <div className={css.tools}>
      <Tooltip label={wrap ? t('code.unwrap') : t('code.wrap')} side="bottom">
        <button className={css.icon} type="button" aria-label={t('code.wrap')} aria-pressed={wrap}
          onClick={() => { setWrap(value => !value); if (!source) selectMode(true) }}><IconWrapOutline16 /></button>
      </Tooltip>
      {onSave !== undefined && <>
        <Tooltip label={t('file.save')} side="bottom">
          <button className={css.icon} type="button" aria-label={t('file.save')} disabled={!dirty || saving}
            onClick={() => { void save() }}><IconCheckOutline16 /></button>
        </Tooltip>
        <Tooltip label={t('file.cancelEdit')} side="bottom">
          <button className={css.icon} type="button" aria-label={t('file.cancelEdit')} disabled={!dirty || saving}
            onClick={cancel}><IconCloseOutline16 /></button>
        </Tooltip>
      </>}
      <Tooltip label={t('file.fullscreen')} side="bottom">
        <button className={css.icon} type="button" aria-label={t('file.fullscreen')}
          onClick={() => { void (document.fullscreenElement === rootRef.current ? document.exitFullscreen() : rootRef.current?.requestFullscreen()) }}>
          <IconFullscreenOutline16 />
        </button>
      </Tooltip>
      </div>
    </div>
    {error !== null && <div className={css.error} role="alert">{t('file.saveError', { message: error })}</div>}
    <div className={css.editor} ref={hostRef} hidden={!source} />
    {!source && htmlFile && <iframe className={css.html} title={path.split('/').at(-1)} sandbox="allow-scripts allow-downloads"
      referrerPolicy="no-referrer" allow="fullscreen" allowFullScreen srcDoc={preview} />}
    {!source && markdownFile && <div className={css.markdown} data-markdown-preview>
      <MarkdownText text={preview.slice(0, 512_000)} codeLabels={codeLabels} />
      {preview.length > 512_000 && <p>{t('file.previewTruncated')}</p>}
    </div>}
  </div>
}
