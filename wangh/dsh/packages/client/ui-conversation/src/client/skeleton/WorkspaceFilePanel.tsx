import { useEffect, useId, useMemo, useRef, useState } from 'react'
import type { ChangeEvent, DragEvent as ReactDragEvent, FormEvent, KeyboardEvent as ReactKeyboardEvent } from 'react'
import {
  IconChevronLeftOutline14,
  IconChevronRightOutline14,
  IconCheckOutline16,
  IconCloseOutline16,
  IconDownloadOutline16,
  IconCodeOutline16,
  IconDataOutline16,
  IconEditOutline16,
  IconFolderClose16,
  IconFolderOpenOutline16,
  IconFullscreenOutline16,
  IconImageOutline16,
  IconListPenOutline16,
  IconPaperclipOutline16,
  IconPlusOutline16,
  IconRefreshOutline16,
  MarkdownText,
  ReadBlock,
  Tooltip,
} from '@deepseek-ai/dsh-client-ui-primitives'
import type { DirectoryListing, IWorkspaces, WorkspaceFileView } from '@deepseek-ai/dsh-client-runtime/client'
import type { ReadBlockLabels } from '@deepseek-ai/dsh-client-ui-primitives'
import type { TranslateNS } from '@deepseek-ai/dsh-client-ui-slots'
import { docxPreviewResult, requestDocxPreview } from './docx-preview-bridge.ts'
import { pptxPreviewResult, requestPptxPreview } from './pptx-preview-bridge.ts'
import css from './WorkspaceFilePanel.module.css'

interface WorkspaceFilePanelProps {
  sessionId: import('@deepseek-ai/dsh-client-runtime/client').SessionId
  cwd: string | undefined
  /** Omit the path to start at the session's fenced workspace root. */
  path?: string
  /** Initial folder for the full Workspace surface; file details ignore it. */
  initialDirectory?: string
  /** Semantic label for the fenced root (never expose its internal path). */
  rootLabel?: string
  workspaces: Pick<IWorkspaces, 'readFile' | 'listDirectory'> & Partial<Pick<IWorkspaces, 'createDirectory'>>
  /** Upload one browser file into the active directory. */
  uploadFile?: (directory: string, file: File) => Promise<string>
  /** Save UTF-8 text through the active chat executor. */
  saveFile?: (path: string, content: string) => Promise<void>
  onOpenFile: (path: string) => void
  /** Return the full workspace surface from a file preview to its explorer. */
  onCloseFile?: () => void
  /** Persist folder navigation in the owning DSH session store. */
  onDirectoryChange?: (path: string) => void
  /** Full workspace uses the resident explorer/viewer split; details stays compact. */
  layout?: 'details' | 'workspace'
  t: TranslateNS<'conversation'>
}

const LANGUAGES: Record<string, string> = {
  c: 'c',
  cc: 'cpp',
  cpp: 'cpp',
  css: 'css',
  go: 'go',
  h: 'c',
  hpp: 'cpp',
  html: 'html',
  htm: 'html',
  java: 'java',
  js: 'javascript',
  jsx: 'jsx',
  json: 'json',
  md: 'markdown',
  mjs: 'javascript',
  py: 'python',
  rb: 'ruby',
  rs: 'rust',
  sh: 'bash',
  sql: 'sql',
  ts: 'typescript',
  tsx: 'tsx',
  txt: 'plaintext',
  text: 'plaintext',
  log: 'plaintext',
  properties: 'ini',
  rst: 'markdown',
  vue: 'vue',
  xml: 'xml',
  yaml: 'yaml',
  yml: 'yaml',
  bat: 'shell',
  conf: 'ini',
  config: 'ini',
  csv: 'csv',
  dockerfile: 'dockerfile',
  env: 'shell',
  ini: 'ini',
  ipynb: 'json',
  ps1: 'powershell',
  toml: 'toml',
  hcl: 'hcl',
}

const IMAGE_EXTENSIONS = new Set(['avif', 'bmp', 'gif', 'ico', 'jpeg', 'jpg', 'png', 'svg', 'webp'])
const MARKDOWN_EXTENSIONS = new Set(['md', 'markdown', 'mdown', 'mkd', 'rst'])
const PPTX_MEDIA_TYPE = 'application/vnd.openxmlformats-officedocument.presentationml.presentation'
const DOCX_MEDIA_TYPE = 'application/vnd.openxmlformats-officedocument.wordprocessingml.document'

const MEDIA_TYPE_BY_EXTENSION: Record<string, string> = {
  avif: 'image/avif',
  bmp: 'image/bmp',
  gif: 'image/gif',
  ico: 'image/x-icon',
  jpeg: 'image/jpeg',
  jpg: 'image/jpeg',
  pdf: 'application/pdf',
  pptx: PPTX_MEDIA_TYPE,
  docx: DOCX_MEDIA_TYPE,
  png: 'image/png',
  svg: 'image/svg+xml',
  webp: 'image/webp',
}

function extension(path: string): string {
  const name = path.split(/[\\/]/).at(-1) ?? path
  if (name.toLowerCase() === 'dockerfile') return 'dockerfile'
  const dot = name.lastIndexOf('.')
  return dot < 0 ? '' : name.slice(dot + 1).toLowerCase()
}

function languageFor(path: string): string | undefined {
  return LANGUAGES[extension(path)]
}

/**
 * MIME values can come from a browser Blob (`type`), the host preview RPC, or
 * an older WangH relay (`media_type`).  Keep the presentation and viewer
 * routing on one canonical value; parameters and casing must not make a PDF
 * render as an opaque download.
 */
function normalizedMediaType(view: WorkspaceFileView): string {
  const legacy = (view as WorkspaceFileView & { media_type?: unknown }).media_type
  const primary = typeof view.mediaType === 'string' ? view.mediaType : ''
  const legacyValue = typeof legacy === 'string' ? legacy : ''
  const normalize = (value: string): string => value.split(';', 1)[0]?.trim().toLowerCase() || ''
  const primaryValue = normalize(primary)
  const legacyValueNormalized = normalize(legacyValue)
  const value =
    primaryValue !== '' && primaryValue !== 'application/octet-stream' && primaryValue !== 'binary/octet-stream'
      ? primaryValue
      : legacyValueNormalized || primaryValue
  if (value !== '' && value !== 'application/octet-stream' && value !== 'binary/octet-stream') return value
  return MEDIA_TYPE_BY_EXTENSION[extension(view.path)] ?? (value || 'application/octet-stream')
}

function parentPath(path: string): string {
  const normalized = path.replace(/[\\/]+$/, '')
  const index = Math.max(normalized.lastIndexOf('/'), normalized.lastIndexOf('\\'))
  if (index <= 0) return normalized.slice(0, 1) || normalized
  if (index === 2 && /^[A-Za-z]:$/.test(normalized.slice(0, index))) {
    return `${normalized.slice(0, index)}${normalized[index]}`
  }
  return normalized.slice(0, index)
}

function inside(root: string | undefined, path: string): boolean {
  if (root === undefined) return false
  const normalize = (value: string): string => {
    const slash = value.replaceAll('\\', '/')
    const trimmed = slash.replace(/\/+$/, '')
    return trimmed || (slash.startsWith('/') ? '/' : '')
  }
  const cleanRoot = normalize(root)
  const cleanPath = normalize(path)
  if (cleanRoot === '/') return cleanPath.startsWith('/')
  return cleanPath === cleanRoot || cleanPath.startsWith(`${cleanRoot}/`)
}

function relativePath(root: string | undefined, path: string): string {
  if (root === undefined || !inside(root, path)) return path.split(/[\\/]/).at(-1) ?? path
  const normalizedRoot = root.replaceAll('\\', '/').replace(/\/+$/u, '')
  const normalizedPath = path.replaceAll('\\', '/')
  const relative = normalizedPath.slice(normalizedRoot.length).replace(/^\/+/, '')
  return relative === '' ? '/' : `/${relative}`
}

function initialBrowserDirectory(
  cwd: string | undefined,
  path: string | undefined,
  initialDirectory: string | undefined,
): string {
  if (path !== undefined) return parentPath(path)
  if (initialDirectory === undefined || initialDirectory === '') return ''
  return cwd === undefined || inside(cwd, initialDirectory) ? initialDirectory : ''
}

const TEXT_PREVIEW_MAX_LINES = 2_000
const TEXT_PREVIEW_MAX_CHARS = 512_000

function linesOf(
  content: string,
  lineLimit: number,
  characterLimit: number,
): {
  lines: { number: number; text: string }[]
  total: number
  truncated: boolean
} {
  const lines: { number: number; text: string }[] = []
  let start = 0
  let number = 1
  let remaining = characterLimit
  let truncated = false
  const append = (end: number): void => {
    if (number > lineLimit || remaining === 0) {
      truncated = true
      return
    }
    const length = Math.min(end - start, remaining)
    lines.push({ number, text: content.slice(start, start + length) })
    remaining -= length
    if (start + length < end) truncated = true
  }
  for (let index = 0; index < content.length; index++) {
    if (content[index] !== '\n') continue
    const end = index > start && content[index - 1] === '\r' ? index - 1 : index
    append(end)
    number += 1
    start = index + 1
  }
  append(content.length)
  return { lines, total: number, truncated }
}

function dataUrl(view: WorkspaceFileView): string {
  const mediaType = normalizedMediaType(view)
  if (view.encoding === 'base64') return `data:${mediaType};base64,${view.content}`
  return `data:${mediaType};charset=utf-8,${encodeURIComponent(view.content)}`
}

/** Keep large browser previews off the iframe URL bar and release them on file changes. */
function useBinaryUrl(view: WorkspaceFileView): string {
  const fallback = useMemo(() => dataUrl(view), [view])
  const mediaType = normalizedMediaType(view)
  const [url, setUrl] = useState(fallback)

  useEffect(() => {
    setUrl(fallback)
    if (view.encoding !== 'base64' || typeof URL.createObjectURL !== 'function') return
    let objectUrl: string | undefined
    try {
      const raw = atob(view.content)
      const bytes = new Uint8Array(raw.length)
      for (let index = 0; index < raw.length; index++) bytes[index] = raw.charCodeAt(index)
      objectUrl = URL.createObjectURL(new Blob([bytes], { type: mediaType }))
      setUrl(objectUrl)
    } catch {
      // Host validation already guarantees base64. Keep the data URL fallback
      // for older browser carriers without Blob URL support.
    }
    return () => {
      if (objectUrl !== undefined) URL.revokeObjectURL(objectUrl)
    }
  }, [fallback, view.content, view.encoding, mediaType])

  return url
}

function formatBytes(size: number): string {
  if (size < 1024) return `${String(size)} B`
  if (size < 1024 * 1024) return `${(size / 1024).toFixed(1)} KB`
  return `${(size / (1024 * 1024)).toFixed(1)} MB`
}

function fileIcon(path: string) {
  const suffix = extension(path)
  if (IMAGE_EXTENSIONS.has(suffix)) return IconImageOutline16
  if (suffix === 'pdf' || suffix === 'docx' || suffix === 'pptx' || MARKDOWN_EXTENSIONS.has(suffix)) {
    return IconListPenOutline16
  }
  return languageFor(path) === undefined ? IconDataOutline16 : IconCodeOutline16
}

function fileKindLabel(path: string, mediaType: string, t: TranslateNS<'conversation'>): string {
  if (mediaType === 'application/pdf' || extension(path) === 'pdf') return t('file.pdf')
  if (mediaType === PPTX_MEDIA_TYPE || extension(path) === 'pptx') return t('file.presentation')
  if (mediaType === DOCX_MEDIA_TYPE || extension(path) === 'docx') return t('file.word')
  if (extension(path) === 'html' || extension(path) === 'htm') return t('file.html')
  if (mediaType.startsWith('image/') || IMAGE_EXTENSIONS.has(extension(path))) return t('file.image')
  if (MARKDOWN_EXTENSIONS.has(extension(path))) return t('file.markdown')
  if (languageFor(path) !== undefined || mediaType.startsWith('text/')) return t('file.code')
  return t('file.binary')
}

function readBlockLabels(t: TranslateNS<'conversation'>): ReadBlockLabels {
  return {
    showing: (shown, total) => t('read.showing', { shown, total }),
    copy: t('copy'),
    copied: t('copied'),
    collapseAria: t('read.collapseAria'),
    collapse: t('read.collapse'),
    expandAria: (hidden) => t('read.expandAria', { n: hidden }),
    expand: (hidden) => t('read.expandRest', { n: hidden }),
  }
}

function FullscreenActions({
  target,
  t,
}: {
  target: { readonly current: HTMLDivElement | null }
  t: TranslateNS<'conversation'>
}) {
  return (
    <>
      <Tooltip label={t('file.fullscreen')} side="bottom" delayMs={400}>
        <button
          type="button"
          className={`${css.iconButton} ${css.enterFullscreen}`}
          aria-label={t('file.fullscreen')}
          onClick={() => { void target.current?.requestFullscreen() }}
        >
          <IconFullscreenOutline16 />
        </button>
      </Tooltip>
      <Tooltip label={t('file.exitFullscreen')} side="bottom" delayMs={400}>
        <button
          type="button"
          className={`${css.iconButton} ${css.exitFullscreen}`}
          aria-label={t('file.exitFullscreen')}
          onClick={() => { void document.exitFullscreen() }}
        >
          <IconCloseOutline16 />
        </button>
      </Tooltip>
    </>
  )
}

function PdfPreview({ view, title, t }: { view: WorkspaceFileView; title: string; t: TranslateNS<'conversation'> }) {
  const root = useRef<HTMLDivElement>(null)
  const url = useBinaryUrl(view)
  const source = `${url}#toolbar=1&navpanes=0&view=FitH`

  return (
    <div className={css.pdf} ref={root} data-pdf-preview="">
      <div className={css.pdfToolbar}>
        <span className={css.pdfKind}>{t('file.pdf')}</span>
        <span className={css.pdfTitle} title={title}>
          {title.split(/[\\/]/).at(-1) ?? title}
        </span>
        <div className={css.pdfActions}>
          <FullscreenActions target={root} t={t} />
          <Tooltip label={t('file.download')} side="bottom" delayMs={400}>
            <a
              className={css.iconButton}
              aria-label={t('file.download')}
              href={url}
              download={title.split(/[\\/]/).at(-1) ?? 'document.pdf'}
            >
              <IconDownloadOutline16 />
            </a>
          </Tooltip>
        </div>
      </div>
      <iframe className={css.document} title={title} src={source} referrerPolicy="no-referrer" />
    </div>
  )
}

type PptxPreviewState =
  | { phase: 'loading' }
  | { phase: 'error' }
  | { phase: 'ready'; slides: string[]; width: number; height: number }

function PptxPreview({
  sessionId,
  workspaceRoot,
  view,
  title,
  t,
}: {
  sessionId: string
  workspaceRoot: string | undefined
  view: WorkspaceFileView
  title: string
  t: TranslateNS<'conversation'>
}) {
  const root = useRef<HTMLDivElement>(null)
  const downloadUrl = useBinaryUrl(view)
  const [state, setState] = useState<PptxPreviewState>({ phase: 'loading' })
  const [slide, setSlide] = useState(0)

  useEffect(() => {
    setState({ phase: 'loading' })
    setSlide(0)
    if (workspaceRoot === undefined || view.encoding !== 'base64') {
      setState({ phase: 'error' })
      return
    }
    let disposed = false
    let timeout: ReturnType<typeof setTimeout> | undefined
    try {
      const request = requestPptxPreview({
        sessionId,
        workspaceRoot,
        path: view.path,
        content: view.content,
      })
      const onMessage = (event: MessageEvent) => {
        const result = pptxPreviewResult(event, request.address, request.parent, request.origin)
        if (result === null || disposed) return
        if (timeout !== undefined) clearTimeout(timeout)
        window.removeEventListener('message', onMessage)
        setState(
          result.ok
            ? { phase: 'ready', slides: result.slides, width: result.width, height: result.height }
            : { phase: 'error' },
        )
      }
      window.addEventListener('message', onMessage)
      timeout = setTimeout(() => {
        if (!disposed) setState({ phase: 'error' })
        window.removeEventListener('message', onMessage)
      }, 60_000)
      return () => {
        disposed = true
        if (timeout !== undefined) clearTimeout(timeout)
        window.removeEventListener('message', onMessage)
      }
    } catch {
      setState({ phase: 'error' })
    }
  }, [sessionId, view.content, view.encoding, view.path, workspaceRoot])

  return (
    <div className={css.presentation} ref={root} data-pptx-preview="">
      <div className={css.pdfToolbar}>
        <span className={css.pdfKind}>{t('file.presentation')}</span>
        <span className={css.pdfTitle} title={title}>
          {title.split(/[\\/]/).at(-1) ?? title}
        </span>
        <div className={css.pdfActions}>
          <FullscreenActions target={root} t={t} />
          <Tooltip label={t('file.download')} side="bottom" delayMs={400}>
            <a
              className={css.iconButton}
              aria-label={t('file.download')}
              href={downloadUrl}
              download={title.split(/[\\/]/).at(-1) ?? 'presentation.pptx'}
            >
              <IconDownloadOutline16 />
            </a>
          </Tooltip>
        </div>
      </div>
      {state.phase === 'loading' && <div className={css.status}>{t('file.presentationLoading')}</div>}
      {state.phase === 'error' && (
        <div className={css.presentationError} role="alert">
          {t('file.presentationError')}
        </div>
      )}
      {state.phase === 'ready' && (
        <div className={css.presentationBody}>
          <div className={css.slideStage} style={{ aspectRatio: `${String(state.width)} / ${String(state.height)}` }}>
            <img
              className={css.slide}
              src={state.slides[slide]}
              alt={t('file.slideAlt', { n: slide + 1 })}
              draggable={false}
            />
          </div>
          <div className={css.slideNavigation}>
            <button
              type="button"
              className={css.iconButton}
              aria-label={t('file.previousSlide')}
              disabled={slide === 0}
              onClick={() => {
                setSlide((current) => Math.max(0, current - 1))
              }}
            >
              <IconChevronLeftOutline14 />
            </button>
            <span>{t('file.slideCount', { current: slide + 1, total: state.slides.length })}</span>
            <button
              type="button"
              className={css.iconButton}
              aria-label={t('file.nextSlide')}
              disabled={slide === state.slides.length - 1}
              onClick={() => {
                setSlide((current) => Math.min(state.slides.length - 1, current + 1))
              }}
            >
              <IconChevronRightOutline14 />
            </button>
          </div>
        </div>
      )}
    </div>
  )
}

type DocxPreviewState = { phase: 'loading' } | { phase: 'error' } | { phase: 'ready'; html: string }

function DocxPreview({
  sessionId,
  workspaceRoot,
  view,
  title,
  t,
}: {
  sessionId: string
  workspaceRoot: string | undefined
  view: WorkspaceFileView
  title: string
  t: TranslateNS<'conversation'>
}) {
  const root = useRef<HTMLDivElement>(null)
  const downloadUrl = useBinaryUrl(view)
  const [state, setState] = useState<DocxPreviewState>({ phase: 'loading' })

  useEffect(() => {
    setState({ phase: 'loading' })
    if (workspaceRoot === undefined || view.encoding !== 'base64') {
      setState({ phase: 'error' })
      return
    }
    let disposed = false
    let timeout: ReturnType<typeof setTimeout> | undefined
    try {
      const request = requestDocxPreview({
        sessionId,
        workspaceRoot,
        path: view.path,
        content: view.content,
      })
      const onMessage = (event: MessageEvent) => {
        const result = docxPreviewResult(event, request.address, request.parent, request.origin)
        if (result === null || disposed) return
        if (timeout !== undefined) clearTimeout(timeout)
        window.removeEventListener('message', onMessage)
        setState(result.ok ? { phase: 'ready', html: result.html } : { phase: 'error' })
      }
      window.addEventListener('message', onMessage)
      timeout = setTimeout(() => {
        if (!disposed) setState({ phase: 'error' })
        window.removeEventListener('message', onMessage)
      }, 60_000)
      return () => {
        disposed = true
        if (timeout !== undefined) clearTimeout(timeout)
        window.removeEventListener('message', onMessage)
      }
    } catch {
      setState({ phase: 'error' })
    }
  }, [sessionId, view.content, view.encoding, view.path, workspaceRoot])

  return (
    <div className={css.word} ref={root} data-docx-preview="">
      <div className={css.pdfToolbar}>
        <span className={css.pdfKind}>{t('file.word')}</span>
        <span className={css.pdfTitle} title={title}>
          {title.split(/[\\/]/).at(-1) ?? title}
        </span>
        <div className={css.pdfActions}>
          <FullscreenActions target={root} t={t} />
          <Tooltip label={t('file.download')} side="bottom" delayMs={400}>
            <a
              className={css.iconButton}
              aria-label={t('file.download')}
              href={downloadUrl}
              download={title.split(/[\\/]/).at(-1) ?? 'document.docx'}
            >
              <IconDownloadOutline16 />
            </a>
          </Tooltip>
        </div>
      </div>
      {state.phase === 'loading' && <div className={css.status}>{t('file.wordLoading')}</div>}
      {state.phase === 'error' && <div className={css.presentationError}>{t('file.wordError')}</div>}
      {state.phase === 'ready' && (
        <article className={css.wordDocument} dangerouslySetInnerHTML={{ __html: state.html }} />
      )}
    </div>
  )
}

function HtmlPreview({
  view,
  title,
  textWindow,
  t,
}: {
  view: WorkspaceFileView
  title: string
  textWindow: ReturnType<typeof linesOf>
  t: TranslateNS<'conversation'>
}) {
  const [source, setSource] = useState(false)
  return (
    <div className={css.html} data-html-preview="">
      <div className={css.htmlToolbar} role="tablist" aria-label={t('file.html')}>
        <button
          type="button"
          role="tab"
          aria-selected={!source}
          className={css.htmlTab}
          data-active={!source || undefined}
          onClick={() => {
            setSource(false)
          }}
        >
          {t('file.preview')}
        </button>
        <button
          type="button"
          role="tab"
          aria-selected={source}
          className={css.htmlTab}
          data-active={source || undefined}
          onClick={() => {
            setSource(true)
          }}
        >
          {t('file.source')}
        </button>
      </div>
      {source ? (
        <div className={css.htmlSource}>
          <ReadBlock
            label={title}
            lines={textWindow.lines}
            totalLines={textWindow.total}
            lang="html"
            maxLines={TEXT_PREVIEW_MAX_LINES}
            surface="editor"
            labels={readBlockLabels(t)}
          />
        </div>
      ) : (
        <iframe
          className={css.htmlFrame}
          title={title}
          sandbox="allow-scripts"
          referrerPolicy="no-referrer"
          srcDoc={view.content}
        />
      )}
    </div>
  )
}

function focusEntry(list: HTMLUListElement | null, index: number): void {
  const buttons = list?.querySelectorAll<HTMLButtonElement>('button[data-workspace-entry]')
  if (buttons === undefined || buttons.length === 0) return
  const next = Math.max(0, Math.min(buttons.length - 1, index))
  buttons[next]?.focus()
}

function handleEntryKeyDown(
  event: ReactKeyboardEvent<HTMLButtonElement>,
  index: number,
  list: HTMLUListElement | null,
): void {
  if (event.key !== 'ArrowDown' && event.key !== 'ArrowUp' && event.key !== 'Home' && event.key !== 'End') return
  const buttons = list?.querySelectorAll<HTMLButtonElement>('button[data-workspace-entry]')
  if (buttons === undefined || buttons.length === 0) return
  event.preventDefault()
  if (event.key === 'Home') focusEntry(list, 0)
  else if (event.key === 'End') focusEntry(list, buttons.length - 1)
  else focusEntry(list, index + (event.key === 'ArrowDown' ? 1 : -1))
}

/** Native DSH workspace file surface: folder breadcrumbs plus bounded previews. */
export function WorkspaceFilePanel({
  sessionId,
  cwd,
  path,
  initialDirectory,
  rootLabel,
  workspaces,
  uploadFile,
  saveFile,
  onOpenFile,
  onCloseFile,
  onDirectoryChange,
  layout = 'details',
  t,
}: WorkspaceFilePanelProps) {
  const [view, setView] = useState<WorkspaceFileView | null>(null)
  const [directory, setDirectory] = useState(() => initialBrowserDirectory(cwd, path, initialDirectory))
  const [listing, setListing] = useState<DirectoryListing | null>(null)
  const [loading, setLoading] = useState(true)
  const [directoryLoading, setDirectoryLoading] = useState(false)
  const [directoryError, setDirectoryError] = useState<string | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [folderEditorOpen, setFolderEditorOpen] = useState(false)
  const [folderName, setFolderName] = useState('')
  const [folderError, setFolderError] = useState<string | null>(null)
  const [folderCreating, setFolderCreating] = useState(false)
  const [uploading, setUploading] = useState(false)
  const [uploadError, setUploadError] = useState<string | null>(null)
  const [dropActive, setDropActive] = useState(false)
  const [directoryRevision, setDirectoryRevision] = useState(0)
  const [editing, setEditing] = useState(false)
  const [draft, setDraft] = useState('')
  const [saving, setSaving] = useState(false)
  const [saveError, setSaveError] = useState<string | null>(null)
  const folderInputRef = useRef<HTMLInputElement>(null)
  const uploadInputRef = useRef<HTMLInputElement>(null)
  const entriesRef = useRef<HTMLUListElement>(null)
  const dragDepthRef = useRef(0)
  const uploadInputId = useId()
  const browserKey = `${String(sessionId)}\u0000${cwd ?? ''}\u0000${path ?? ''}\u0000${initialDirectory ?? ''}`
  const browserKeyRef = useRef(browserKey)
  const browserChanged = browserKeyRef.current !== browserKey
  if (browserChanged) browserKeyRef.current = browserKey
  const browserDirectory = browserChanged ? initialBrowserDirectory(cwd, path, initialDirectory) : directory
  const activeListing =
    listing !== null && (browserDirectory === '' || listing.path === browserDirectory) ? listing : null
  const activeDirectory = activeListing?.path ?? browserDirectory
  const workspaceRoot = browserChanged ? cwd : (activeListing?.home ?? listing?.home ?? cwd)
  let requestedDirectory = browserDirectory
  if (browserDirectory !== '' && cwd !== undefined && !inside(cwd, browserDirectory)) {
    requestedDirectory = ''
  } else if (browserDirectory !== '' && listing !== null && !inside(listing.home, browserDirectory)) {
    requestedDirectory = listing.home
  }

  // The panel instance is retained while the details surface switches from
  // one file to another. Keep the folder navigator anchored to the new file's
  // parent instead of leaving it on the previous preview directory.
  useEffect(() => {
    setDirectory(initialBrowserDirectory(cwd, path, initialDirectory))
  }, [browserKey, cwd, initialDirectory, path])

  useEffect(() => {
    setListing(null)
  }, [cwd, sessionId])

  const openDirectory = (next: string) => {
    setUploadError(null)
    setDirectory(next)
    onDirectoryChange?.(next)
  }

  useEffect(() => {
    if (path === undefined) {
      setLoading(false)
      setError(null)
      setView(null)
      return
    }
    if (workspaceRoot !== undefined && !inside(workspaceRoot, path)) {
      setLoading(false)
      setError(t('file.outsideWorkspace'))
      setView(null)
      return
    }
    let disposed = false
    const controller = new AbortController()
    setLoading(true)
    setError(null)
    setView(null)
    void workspaces
      .readFile(sessionId, path, controller.signal)
      .then((next) => {
        if (disposed) return
        setView(next)
        setLoading(false)
      })
      .catch((reason: unknown) => {
        if (disposed || controller.signal.aborted) return
        setLoading(false)
        setError(reason instanceof Error ? reason.message : String(reason))
      })
    return () => {
      disposed = true
      controller.abort()
    }
  }, [path, sessionId, t, workspaces, workspaceRoot])

  useEffect(() => {
    setEditing(false)
    setDraft(view?.encoding === 'utf8' ? view.content : '')
    setSaving(false)
    setSaveError(null)
  }, [view?.path, view?.content, view?.encoding])

  useEffect(() => {
    // An omitted path asks the Host for this session's fenced root. The Host
    // owns that root in embedded WangH sessions; cwd is only a projection and
    // may still describe the previous DSH session while a rebind settles.
    if (requestedDirectory !== directory) {
      setListing(null)
      setDirectoryLoading(false)
      setDirectoryError(null)
      setDirectory(requestedDirectory)
      return
    }
    let disposed = false
    const controller = new AbortController()
    setDirectoryLoading(true)
    setDirectoryError(null)
    void workspaces
      .listDirectory(requestedDirectory || undefined, controller.signal, sessionId)
      .then((next) => {
        if (disposed) return
        setListing(next)
        setDirectoryLoading(false)
      })
      .catch((reason: unknown) => {
        if (disposed || controller.signal.aborted) return
        setListing(null)
        setDirectoryLoading(false)
        setDirectoryError(reason instanceof Error ? reason.message : String(reason))
      })
    return () => {
      disposed = true
      controller.abort()
    }
  }, [cwd, directory, requestedDirectory, sessionId, workspaces, directoryRevision])

  useEffect(() => {
    if (folderEditorOpen) folderInputRef.current?.focus()
  }, [folderEditorOpen])

  const directoryIsActive = activeListing !== null && inside(activeListing.home, activeDirectory)
  const canCreateFolder =
    typeof workspaces.createDirectory === 'function' && directoryIsActive && !directoryLoading && !uploading
  const canUpload = uploadFile !== undefined && directoryIsActive && !directoryLoading && !folderCreating && !uploading

  const cancelFolder = () => {
    if (folderCreating) return
    setFolderEditorOpen(false)
    setFolderName('')
    setFolderError(null)
  }

  const createFolder = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault()
    if (!canCreateFolder || workspaces.createDirectory === undefined) return
    const name = folderName.trim()
    if (!name || name === '.' || name === '..' || /[/\\]/.test(name)) {
      setFolderError(t('file.invalidFolderName'))
      return
    }
    setFolderCreating(true)
    setFolderError(null)
    try {
      await workspaces.createDirectory(activeDirectory, name, sessionId)
      setFolderEditorOpen(false)
      setFolderName('')
      setDirectoryRevision((value) => value + 1)
    } catch (reason: unknown) {
      setFolderError(reason instanceof Error ? reason.message : String(reason))
    } finally {
      setFolderCreating(false)
    }
  }

  const uploadFiles = async (files: readonly File[]) => {
    if (!canUpload || files.length === 0) return
    setUploading(true)
    setUploadError(null)
    let uploaded = false
    try {
      for (const file of files) {
        await uploadFile(activeDirectory, file)
        uploaded = true
      }
    } catch (reason: unknown) {
      setUploadError(reason instanceof Error ? reason.message : String(reason))
    } finally {
      setUploading(false)
      if (uploaded) setDirectoryRevision((value) => value + 1)
    }
  }

  const uploadFromInput = (event: ChangeEvent<HTMLInputElement>) => {
    const input = event.currentTarget
    const files = Array.from(input.files ?? [])
    input.value = ''
    void uploadFiles(files)
  }

  const containsFiles = (event: ReactDragEvent<HTMLElement>): boolean =>
    Array.from(event.dataTransfer.types).includes('Files')

  const enterDropTarget = (event: ReactDragEvent<HTMLElement>) => {
    if (!canUpload || !containsFiles(event)) return
    event.preventDefault()
    dragDepthRef.current += 1
    setDropActive(true)
  }

  const leaveDropTarget = (event: ReactDragEvent<HTMLElement>) => {
    if (!dropActive || !containsFiles(event)) return
    event.preventDefault()
    dragDepthRef.current = Math.max(0, dragDepthRef.current - 1)
    if (dragDepthRef.current === 0) setDropActive(false)
  }

  const dropFiles = (event: ReactDragEvent<HTMLElement>) => {
    if (!canUpload || !containsFiles(event)) return
    event.preventDefault()
    dragDepthRef.current = 0
    setDropActive(false)
    void uploadFiles(Array.from(event.dataTransfer.files))
  }

  const startEditing = () => {
    if (!editable || view?.encoding !== 'utf8') return
    setDraft(view.content)
    setSaveError(null)
    setEditing(true)
  }

  const cancelEditing = () => {
    if (saving) return
    setDraft(view?.encoding === 'utf8' ? view.content : '')
    setSaveError(null)
    setEditing(false)
  }

  const saveEditing = async () => {
    if (saveFile === undefined || view?.encoding !== 'utf8' || saving) return
    setSaving(true)
    setSaveError(null)
    try {
      await saveFile(view.path, draft)
      const size = new TextEncoder().encode(draft).byteLength
      setView({ ...view, content: draft, size })
      setEditing(false)
      setDirectoryRevision((value) => value + 1)
    } catch (reason: unknown) {
      setSaveError(reason instanceof Error ? reason.message : String(reason))
    } finally {
      setSaving(false)
    }
  }

  const editKeyDown = (event: ReactKeyboardEvent<HTMLTextAreaElement>) => {
    if ((event.metaKey || event.ctrlKey) && event.key.toLowerCase() === 's') {
      event.preventDefault()
      void saveEditing()
      return
    }
    if (event.key !== 'Tab') return
    event.preventDefault()
    const textarea = event.currentTarget
    const start = textarea.selectionStart
    const end = textarea.selectionEnd
    const next = `${draft.slice(0, start)}  ${draft.slice(end)}`
    setDraft(next)
    requestAnimationFrame(() => {
      textarea.selectionStart = start + 2
      textarea.selectionEnd = start + 2
    })
  }

  const lang = useMemo(() => (path === undefined ? undefined : languageFor(path)), [path])
  const mediaType = view === null ? '' : normalizedMediaType(view)
  const isPdf =
    path !== undefined && view?.encoding === 'base64' && (mediaType === 'application/pdf' || extension(path) === 'pdf')
  const isImage =
    path !== undefined &&
    view?.encoding === 'base64' &&
    (mediaType.startsWith('image/') || IMAGE_EXTENSIONS.has(extension(path)))
  const isPptx =
    path !== undefined && view?.encoding === 'base64' && (mediaType === PPTX_MEDIA_TYPE || extension(path) === 'pptx')
  const isDocx =
    path !== undefined && view?.encoding === 'base64' && (mediaType === DOCX_MEDIA_TYPE || extension(path) === 'docx')
  const isMarkdown = path !== undefined && view?.encoding === 'utf8' && MARKDOWN_EXTENSIONS.has(extension(path))
  const isHtml = path !== undefined && view?.encoding === 'utf8' && ['html', 'htm'].includes(extension(path))
  const editable = saveFile !== undefined && view?.encoding === 'utf8'
  const textWindow = useMemo(
    () =>
      view?.encoding === 'utf8'
        ? linesOf(view.content, TEXT_PREVIEW_MAX_LINES, TEXT_PREVIEW_MAX_CHARS)
        : { lines: [], total: 0, truncated: false },
    [view],
  )
  const markdownText = useMemo(() => {
    if (view?.encoding !== 'utf8') return ''
    return textWindow.truncated ? textWindow.lines.map((line) => line.text).join('\n') : view.content
  }, [textWindow, view])
  const markdownCodeLabels = useMemo(() => ({ copyLabel: t('copy'), copiedLabel: t('copied') }), [t])
  const title = view === null ? (path === undefined ? activeDirectory : path) : view.path
  const displayTitle = relativePath(workspaceRoot, title)
  const rootMode = path === undefined
  let previewKind = view?.encoding === 'utf8' ? 'code' : 'binary'
  if (isHtml) previewKind = 'html'
  if (isMarkdown) previewKind = 'markdown'
  if (isDocx) previewKind = 'word'
  if (isPptx) previewKind = 'presentation'
  if (isImage) previewKind = 'image'
  if (isPdf) previewKind = 'pdf'

  const browser = (
    <aside className={css.browser} aria-label={t('file.explorer')}>
      {uploadFile !== undefined && (
        <input
          id={uploadInputId}
          ref={uploadInputRef}
          className={css.hiddenInput}
          type="file"
          multiple
          disabled={!canUpload}
          data-workspace-upload=""
          onChange={uploadFromInput}
        />
      )}
      <div className={css.toolbar}>
        <button
          type="button"
          className={css.back}
          aria-label={t('file.parent')}
          disabled={workspaceRoot === undefined || !directoryIsActive || activeDirectory === workspaceRoot}
          onClick={() => {
            openDirectory(parentPath(activeDirectory))
          }}
        >
          <IconChevronLeftOutline14 />
        </button>
        <div className={css.path} title={relativePath(workspaceRoot, activeDirectory)}>
          {relativePath(workspaceRoot, activeDirectory)}
        </div>
        <Tooltip label={t('file.refresh')} side="bottom" delayMs={400}>
          <button
            type="button"
            className={css.iconButton}
            aria-label={t('file.refresh')}
            disabled={directoryLoading}
            onClick={() => {
              setDirectoryRevision((value) => value + 1)
            }}
          >
            <IconRefreshOutline16 />
          </button>
        </Tooltip>
        {uploadFile !== undefined && (
          <Tooltip
            label={uploading ? t('file.uploading') : t('file.upload')}
            side="bottom"
            delayMs={400}
            disabled={!canUpload}
          >
            <label
              className={css.iconButton}
              aria-label={uploading ? t('file.uploading') : t('file.upload')}
              aria-disabled={!canUpload}
              role="button"
              tabIndex={canUpload ? 0 : -1}
              htmlFor={canUpload ? uploadInputId : undefined}
              onClick={(event) => {
                if (!canUpload) event.preventDefault()
              }}
              onKeyDown={(event) => {
                if (!canUpload || (event.key !== 'Enter' && event.key !== ' ')) return
                event.preventDefault()
                uploadInputRef.current?.click()
              }}
            >
              <IconPaperclipOutline16 />
            </label>
          </Tooltip>
        )}
        {workspaces.createDirectory !== undefined && (
          <Tooltip label={t('file.newFolder')} side="bottom" delayMs={400}>
            <button
              type="button"
              className={css.iconButton}
              aria-label={t('file.newFolder')}
              disabled={!canCreateFolder}
              onClick={() => {
                setFolderError(null)
                setFolderEditorOpen(true)
              }}
            >
              <IconPlusOutline16 />
            </button>
          </Tooltip>
        )}
      </div>

      {folderEditorOpen && (
        <form
          className={css.newFolder}
          onSubmit={(event) => {
            void createFolder(event)
          }}
        >
          <label className={css.newFolderLabel} htmlFor="dsh-new-folder">
            {t('file.newFolder')}
          </label>
          <input
            ref={folderInputRef}
            id="dsh-new-folder"
            className={css.newFolderInput}
            value={folderName}
            onChange={(event) => {
              setFolderName(event.target.value)
            }}
            placeholder={t('file.newFolderName')}
            autoComplete="off"
            disabled={folderCreating}
          />
          <button
            type="submit"
            className={css.iconButton}
            aria-label={t('file.createFolder')}
            disabled={folderCreating || folderName.trim() === ''}
          >
            <IconCheckOutline16 />
          </button>
          <button
            type="button"
            className={css.iconButton}
            aria-label={t('file.cancelFolder')}
            disabled={folderCreating}
            onClick={cancelFolder}
          >
            <IconCloseOutline16 />
          </button>
          {folderError !== null && (
            <div className={css.newFolderError} role="alert">
              {folderError}
            </div>
          )}
        </form>
      )}

      {uploadError !== null && (
        <div className={css.uploadError} role="alert">
          {uploadError}
        </div>
      )}

      {listing !== null && listing.crumbs.length > 0 && (
        <nav className={css.crumbs} aria-label={t('file.breadcrumbs')}>
          {listing.crumbs
            .filter((crumb) => inside(workspaceRoot, crumb.path))
            .map((crumb) => (
              <button
                type="button"
                className={css.crumb}
                key={crumb.path}
                onClick={() => {
                  openDirectory(crumb.path)
                }}
              >
                {crumb.path === listing.home && rootLabel?.trim() ? rootLabel : crumb.name}
              </button>
            ))}
        </nav>
      )}

      <div className={css.entryViewport}>
        {listing !== null && listing.entries.length > 0 && (
          <ul ref={entriesRef} className={css.entries} aria-label={t('file.entries')}>
            {listing.entries.map((entry, index) => {
              const file = entry.kind === 'file'
              const FileIcon = fileIcon(entry.path)
              return (
                <li className={css.entryItem} key={entry.path}>
                  <button
                    type="button"
                    className={file ? css.file : css.folder}
                    data-workspace-entry=""
                    data-active={file && !rootMode && entry.path === title ? '' : undefined}
                    aria-current={file && !rootMode && entry.path === title ? 'page' : undefined}
                    aria-label={
                      entry.kind === 'file'
                        ? `${entry.name}${entry.size === undefined ? '' : `, ${formatBytes(entry.size)}`}`
                        : `${entry.name}, ${t('file.folders')}`
                    }
                    aria-keyshortcuts="ArrowDown ArrowUp Home End"
                    title={relativePath(workspaceRoot, entry.path)}
                    onKeyDown={(event) => {
                      handleEntryKeyDown(event, index, entriesRef.current)
                    }}
                    onClick={() => {
                      if (file) onOpenFile(entry.path)
                      else openDirectory(entry.path)
                    }}
                  >
                    {file ? (
                      <>
                        <span className={css.entryMarker} aria-hidden />
                        <FileIcon className={css.fileIcon} />
                      </>
                    ) : (
                      <>
                        <IconChevronRightOutline14 className={css.entryMarker} />
                        <IconFolderClose16 className={css.folderIcon} />
                      </>
                    )}
                    <span className={css.entryName}>{entry.name}</span>
                    {file && entry.size !== undefined && (
                      <span className={css.entrySize}>{formatBytes(entry.size)}</span>
                    )}
                  </button>
                </li>
              )
            })}
          </ul>
        )}
        {listing !== null && listing.entries.length === 0 && !directoryLoading && (
          <div className={css.emptyFolder} role="status">
            {t('file.emptyFolder')}
          </div>
        )}
        {listing?.truncated === true && (
          <div className={css.truncated} role="status">
            {t('file.truncated')}
          </div>
        )}
        {directoryError !== null && !directoryLoading && (
          <div className={css.directoryError} role="alert">
            <span>{directoryError}</span>
            <button
              type="button"
              onClick={() => {
                setDirectoryRevision((value) => value + 1)
              }}
            >
              {t('file.retryFolder')}
            </button>
          </div>
        )}
        {directoryLoading && <div className={css.status}>{t('file.loadingFolder')}</div>}
      </div>
    </aside>
  )

  const preview = (
    <section className={css.viewer} aria-label={t('file.viewer')}>
      {path !== undefined && (
        <div className={css.viewerToolbar}>
          {layout === 'workspace' && onCloseFile !== undefined && (
            <Tooltip label={t('file.backToExplorer')} side="bottom" delayMs={400}>
              <button
                type="button"
                className={css.iconButton}
                aria-label={t('file.backToExplorer')}
                disabled={saving}
                onClick={onCloseFile}
              >
                <IconChevronLeftOutline14 />
              </button>
            </Tooltip>
          )}
          {(() => {
            const FileIcon = fileIcon(title)
            return <FileIcon className={css.viewerIcon} />
          })()}
          <span className={css.viewerTitle} title={displayTitle}>
            {title.split(/[\\/]/).at(-1) ?? title}
          </span>
          <span className={css.meta} data-file-media-type={mediaType}>
            {view === null ? '' : formatBytes(view.size)}
          </span>
          {editable && !editing && (
            <Tooltip label={t('file.edit')} side="bottom" delayMs={400}>
              <button
                type="button"
                className={css.iconButton}
                aria-label={t('file.edit')}
                onClick={startEditing}
              >
                <IconEditOutline16 />
              </button>
            </Tooltip>
          )}
          {editing && (
            <div className={css.editActions}>
              <Tooltip label={saving ? t('file.saving') : t('file.save')} side="bottom" delayMs={400}>
                <button
                  type="button"
                  className={css.iconButton}
                  aria-label={saving ? t('file.saving') : t('file.save')}
                  disabled={saving || draft === view?.content}
                  onClick={() => { void saveEditing() }}
                >
                  <IconCheckOutline16 />
                </button>
              </Tooltip>
              <Tooltip label={t('file.cancelEdit')} side="bottom" delayMs={400}>
                <button
                  type="button"
                  className={css.iconButton}
                  aria-label={t('file.cancelEdit')}
                  disabled={saving}
                  onClick={cancelEditing}
                >
                  <IconCloseOutline16 />
                </button>
              </Tooltip>
            </div>
          )}
        </div>
      )}
      <div
        className={css.preview}
        data-workspace-root={rootMode || undefined}
        data-preview-kind={previewKind}
        data-editing={editing || undefined}
      >
        {editing && draft !== view?.content && (
          <div className={css.unsaved} role="status">{t('file.unsaved')}</div>
        )}
        {saveError !== null && (
          <div className={css.saveError} role="alert">{t('file.saveError', { message: saveError })}</div>
        )}
        {loading && <div className={css.status}>{t('file.loading')}</div>}
        {!loading && error !== null && <div className={css.error}>{error}</div>}
        {!loading && error === null && rootMode && (
          <div className={css.emptyPreview}>
            <IconFolderOpenOutline16 size={36} />
            <strong>{t('file.openTitle')}</strong>
            <span>{t('file.openHint')}</span>
          </div>
        )}
        {!loading && error === null && editing && view?.encoding === 'utf8' && (
          <textarea
            className={css.editor}
            aria-label={t('file.edit')}
            value={draft}
            onChange={(event) => { setDraft(event.target.value) }}
            onKeyDown={editKeyDown}
            spellCheck={false}
            autoFocus
          />
        )}
        {!loading && error === null && !editing && view !== null && view.encoding === 'utf8' && isMarkdown && (
          <div className={css.markdownPreview} data-markdown-preview="">
            <MarkdownText text={markdownText} codeLabels={markdownCodeLabels} />
          </div>
        )}
        {!loading && error === null && !editing && view !== null && view.encoding === 'utf8' && !isMarkdown && !isHtml && (
          <ReadBlock
            label={displayTitle}
            lines={textWindow.lines}
            totalLines={textWindow.total}
            lang={lang}
            maxLines={layout === 'workspace' ? TEXT_PREVIEW_MAX_LINES : 40}
            surface={layout === 'workspace' ? 'editor' : 'card'}
            labels={readBlockLabels(t)}
            className={css.codePreview}
          />
        )}
        {!loading && error === null && !editing && view?.encoding === 'utf8' && textWindow.truncated && (
          <div className={css.truncated} role="status">
            {t('file.previewTruncated')}
          </div>
        )}
        {!loading && error === null && !editing && view !== null && isPdf && <PdfPreview view={view} title={displayTitle} t={t} />}
        {!loading && error === null && !editing && view !== null && isImage && (
          <img className={css.image} src={dataUrl(view)} alt={displayTitle} />
        )}
        {!loading && error === null && !editing && view !== null && isPptx && (
          <PptxPreview sessionId={sessionId} workspaceRoot={workspaceRoot} view={view} title={displayTitle} t={t} />
        )}
        {!loading && error === null && !editing && view !== null && isDocx && (
          <DocxPreview sessionId={sessionId} workspaceRoot={workspaceRoot} view={view} title={displayTitle} t={t} />
        )}
        {!loading && error === null && !editing && view !== null && isHtml && (
          <HtmlPreview key={view.path} view={view} title={displayTitle} textWindow={textWindow} t={t} />
        )}
        {!loading &&
          error === null &&
          !editing &&
          view !== null &&
          view.encoding === 'base64' &&
          !isPdf &&
          !isImage &&
          !isPptx &&
          !isDocx && (
            <div className={css.binary}>
              <div className={css.binaryTitle}>{fileKindLabel(displayTitle, mediaType, t)}</div>
              <div className={css.binaryMime}>{mediaType}</div>
              <div className={css.binaryMeta}>{formatBytes(view.size)}</div>
              <a
                className={css.download}
                href={dataUrl(view)}
                download={displayTitle.split(/[\\/]/).at(-1) ?? 'download'}
              >
                {t('file.download')}
              </a>
            </div>
          )}
      </div>
    </section>
  )

  return (
    <div
      className={css.root}
      data-workspace-file-panel=""
      data-layout={layout}
      data-drop-active={dropActive || undefined}
      onDragEnter={enterDropTarget}
      onDragOver={(event) => {
        if (!canUpload || !containsFiles(event)) return
        event.preventDefault()
        event.dataTransfer.dropEffect = 'copy'
      }}
      onDragLeave={leaveDropTarget}
      onDrop={dropFiles}
    >
      {dropActive && (
        <div className={css.dropTarget} role="status">
          <IconPaperclipOutline16 />
          <span>{t('file.dropUpload')}</span>
        </div>
      )}
      <div className={css.layout}>
        {layout === 'workspace' ? (
          <>
            {browser}
            {preview}
          </>
        ) : (
          <>
            {browser}
            {preview}
          </>
        )}
      </div>
    </div>
  )
}
