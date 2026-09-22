import { lazy, Suspense, useEffect, useId, useMemo, useRef, useState } from 'react'
import type { ChangeEvent, CSSProperties, DragEvent as ReactDragEvent, FormEvent, KeyboardEvent as ReactKeyboardEvent } from 'react'
import {
  IconChevronLeftOutline14,
  IconChevronRightOutline14,
  IconCheckOutline16,
  IconCloseOutline16,
  IconDownloadOutline16,
  IconEditOutline16,
  IconFolderClose16,
  IconFolderOpenOutline16,
  IconFullscreenOutline16,
  IconPaperclipOutline16,
  IconPlusOutline16,
  IconRefreshOutline16,
  IconTrashOutline16,
  LinkIcon,
  classifyLinkPath,
  Tooltip,
} from '@deepseek-ai/dsh-client-ui-primitives'
import type { DirectoryListing, IWorkspaces, WorkspaceFileView } from '@deepseek-ai/dsh-client-runtime/client'
import type { TranslateNS } from '@deepseek-ai/dsh-client-ui-slots'
import { docxPreviewResult, materializeDocxPreview, requestDocxPreview } from './docx-preview-bridge.ts'
import { pptxPreviewResult, requestPptxPreview } from './pptx-preview-bridge.ts'
import { FilePreviewActions } from './FilePreviewActions.tsx'
import { FileChangesMenu } from './FileChangesMenu.tsx'
import { useUploadQueue } from './useUploadQueue.ts'
import { UploadProgressList } from './UploadProgressList.tsx'
import { uploadItemsFromFiles, uploadItemsFromDrop, uploadDirectory, type UploadItem } from './upload-items.ts'
import type { WorkspaceFileChange, WorkspaceManualFileChange } from '../contract/slots.ts'
import css from './WorkspaceFilePanel.module.css'

const WorkspaceTextEditor = lazy(async () => ({ default: (await import('./WorkspaceTextEditor.tsx')).WorkspaceTextEditor }))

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
  uploadFile?: (directory: string, file: File, signal?: AbortSignal, progress?: (loaded: number, total: number) => void) => Promise<string>
  /** Save UTF-8 text through the active chat executor. */
  saveFile?: (path: string, content: string, previousContent?: string) => Promise<void>
  /** Original file download, including files too large to preview. */
  downloadUrl?: (path: string) => string
  changeEntry?: (path: string, action: 'rename' | 'trash', name?: string) => Promise<void>
  listChanges?: () => WorkspaceFileChange[]
  compareFiles?: import('../contract/file-comparison.ts').CompareWorkspaceFiles
  manualChanges?: readonly WorkspaceManualFileChange[]
  changeVersion?: number | undefined
  onOpenChange?: (change: WorkspaceFileChange) => void
  onReference?: (path: string, text: string, isDirectory?: boolean) => boolean
  onOpenFile: (path: string) => void
  /** Return the full workspace surface from a file preview to its explorer. */
  onCloseFile?: () => void
  /** Persist folder navigation in the owning DSH session store. */
  onDirectoryChange?: (path: string) => void
  treeWidth?: number
  onTreeWidthChange?: (percent: number) => void
  /** Full workspace uses the resident explorer/viewer split; details stays compact. */
  layout?: 'details' | 'workspace'
  /** Composer-cache inspection has no directory operations or workspace root. */
  previewOnly?: boolean
  /** Cache identity for Office previews without a Workspace file path. */
  attachmentId?: string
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
  cjs: 'javascript',
  cts: 'typescript',
  mts: 'typescript',
  cxx: 'cpp',
  hh: 'cpp',
  cs: 'csharp',
  kt: 'kotlin',
  kts: 'kotlin',
  swift: 'swift',
  php: 'php',
  lua: 'lua',
  r: 'r',
  rmd: 'markdown',
  scss: 'scss',
  less: 'less',
  svelte: 'svelte',
  mdx: 'mdx',
  markdown: 'markdown',
  jsonc: 'jsonc',
  diff: 'diff',
  patch: 'diff',
  zsh: 'bash',
  bash: 'bash',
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
  attachmentId,
  view,
  title,
  t,
}: {
  sessionId: string
  workspaceRoot: string | undefined
  attachmentId?: string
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
        ...(attachmentId === undefined ? {} : { attachmentId }),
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
  }, [sessionId, view.content, view.encoding, view.path, workspaceRoot, attachmentId])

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
                setSlide(current => Math.max(0, current - 1))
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
                setSlide(current => Math.min(state.slides.length - 1, current + 1))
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
  attachmentId,
  view,
  title,
  t,
}: {
  sessionId: string
  workspaceRoot: string | undefined
  attachmentId?: string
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
    let release: (() => void) | undefined
    try {
      const request = requestDocxPreview({
        sessionId,
        workspaceRoot,
        ...(attachmentId === undefined ? {} : { attachmentId }),
        path: view.path,
        content: view.content,
      })
      const onMessage = (event: MessageEvent) => {
        const result = docxPreviewResult(event, request.address, request.parent, request.origin)
        if (result === null || disposed) return
        if (timeout !== undefined) clearTimeout(timeout)
        window.removeEventListener('message', onMessage)
        if (!result.ok) { setState({ phase: 'error' }); return }
        try {
          const preview = materializeDocxPreview(result)
          release = preview.release
          setState({ phase: 'ready', html: preview.html })
        } catch {
          setState({ phase: 'error' })
        }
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
        release?.()
      }
    } catch {
      setState({ phase: 'error' })
    }
  }, [sessionId, view.content, view.encoding, view.path, workspaceRoot, attachmentId])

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
  downloadUrl,
  changeEntry,
  listChanges,
  manualChanges,
  changeVersion,
  onOpenChange,
  onReference,
  compareFiles,
  onOpenFile,
  onCloseFile,
  onDirectoryChange,
  treeWidth = 34,
  onTreeWidthChange,
  layout = 'details',
  previewOnly = false,
  attachmentId,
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
  const [uploadError, setUploadError] = useState<string | null>(null)
  const [dropActive, setDropActive] = useState(false)
  const [directoryRevision, setDirectoryRevision] = useState(0)
  const [directories, setDirectories] = useState<Record<string, DirectoryListing>>({})
  const [expanded, setExpanded] = useState<ReadonlySet<string>>(new Set())
  const [filter, setFilter] = useState('')
  const [entryAction, setEntryAction] = useState<{ path: string; action: 'rename' | 'trash'; name: string } | null>(null)
  const [entryBusy, setEntryBusy] = useState(false)
  const [entryError, setEntryError] = useState<string | null>(null)
  const [saving, setSaving] = useState(false)
  const textDrafts = useRef(new Map<string, string>())
  const folderInputRef = useRef<HTMLInputElement>(null)
  const uploadInputRef = useRef<HTMLInputElement>(null)
  const folderUploadRef = useRef<HTMLInputElement>(null)
  const entriesRef = useRef<HTMLUListElement>(null)
  const dragDepthRef = useRef(0)
  const layoutRef = useRef<HTMLDivElement>(null)
  const previewRef = useRef<HTMLDivElement>(null)
  const splitDrag = useRef<{ left: number; width: number; percent: number } | null>(null)
  const directoryCache = useRef(new Map<string, DirectoryListing>())
  const fileCache = useRef(new Map<string, WorkspaceFileView>())
  const currentView = useRef<{ key: string; view: WorkspaceFileView | null }>({ key: '', view: null })
  const pendingDirectories = useRef(new Map<string, Promise<DirectoryListing>>())
  const splitFrame = useRef<number | null>(null)
  const operationScope = useRef(new AbortController())
  const selectedPath = useRef(path)
  selectedPath.current = path
  const uploadInputId = useId()
  const browserKey = `${String(sessionId)}\u0000${cwd ?? ''}`
  const displayedView = currentView.current
  currentView.current = { key: browserKey, view: displayedView.key === browserKey ? view : null }
  const uploads = useUploadQueue(browserKey)
  const uploading = uploads.busy
  const completedUploads = useRef(false)
  const browserKeyRef = useRef(browserKey)
  const browserChanged = browserKeyRef.current !== browserKey
  if (browserChanged) browserKeyRef.current = browserKey
  const browserDirectory = browserChanged ? initialBrowserDirectory(cwd, path, initialDirectory) : directory
  const activeListing =
    listing !== null && (browserDirectory === '' || listing.path === browserDirectory) ? listing : null
  const activeDirectory = activeListing?.path ?? browserDirectory
  const workspaceRoot = previewOnly ? undefined : browserChanged ? cwd : (activeListing?.home ?? listing?.home ?? cwd)
  let requestedDirectory = browserDirectory
  if (browserDirectory !== '' && cwd !== undefined && !inside(cwd, browserDirectory)) {
    requestedDirectory = ''
  } else if (browserDirectory !== '' && listing !== null && !inside(listing.home, browserDirectory)) {
    requestedDirectory = listing.home
  }

  useEffect(() => {
    const controller = new AbortController()
    operationScope.current = controller
    setDirectory(initialBrowserDirectory(cwd, path, initialDirectory))
    setExpanded(new Set())
    setEntryAction(null)
    setEntryBusy(false)
    setEntryError(null)
    setFolderEditorOpen(false)
    setFolderCreating(false)
    completedUploads.current = false
    setUploadError(null)
    setFilter('')
    textDrafts.current.clear()
    return () => { controller.abort() }
  }, [browserKey])

  useEffect(() => {
    if (!uploading && completedUploads.current) {
      completedUploads.current = false
      setDirectoryRevision(value => value + 1)
    }
  }, [uploading])

  useEffect(() => {
    if (path !== undefined) setDirectory(parentPath(path))
  }, [path])

  useEffect(() => {
    setListing(null)
    setDirectories({})
  }, [cwd, sessionId])

  useEffect(() => {
    directoryCache.current = new Map()
    pendingDirectories.current = new Map()
    fileCache.current = new Map()
  }, [cwd, sessionId, directoryRevision, changeVersion])

  useEffect(() => () => {
    if (splitFrame.current !== null) cancelAnimationFrame(splitFrame.current)
  }, [])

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
    const cache = fileCache.current
    const cached = cache.get(path)
    if (cached !== undefined) {
      setView(cached)
      setLoading(false)
      setError(null)
      return
    }
    const sameFile = currentView.current.key === browserKey && currentView.current.view?.path === path
    setLoading(!sameFile)
    setError(null)
    if (!sameFile) setView(null)
    void workspaces
      .readFile(sessionId, path, controller.signal)
      .then((next) => {
        if (disposed) return
        cache.delete(path)
        cache.set(path, next)
        let bytes = [...cache.values()].reduce((sum, file) => sum + file.size, 0)
        for (const [key, file] of cache) {
          if (cache.size <= 8 && bytes <= 32 * 1024 * 1024) break
          bytes -= file.size
          cache.delete(key)
        }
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
  }, [path, sessionId, t, workspaces, workspaceRoot, changeVersion, directoryRevision])

  useEffect(() => {
    // An omitted path asks the Host for this session's fenced root. The Host
    // owns that root in embedded WangH sessions; cwd is only a projection and
    // may still describe the previous DSH session while a rebind settles.
    if (previewOnly) return
    if (requestedDirectory !== directory) {
      setListing(null)
      setDirectoryLoading(false)
      setDirectoryError(null)
      setDirectory(requestedDirectory)
      return
    }
    let disposed = false
    const controller = operationScope.current
    const cache = directoryCache.current
    const pending = pendingDirectories.current
    const cached = cache.get(requestedDirectory)
    if (cached !== undefined) setListing(cached)
    setDirectoryLoading(cached === undefined)
    setDirectoryError(null)
    const requestedPaths = [requestedDirectory]
    if (layout === 'workspace' && workspaceRoot !== undefined && requestedDirectory !== '') {
      let ancestor = requestedDirectory
      while (ancestor !== workspaceRoot && inside(workspaceRoot, ancestor)) {
        ancestor = parentPath(ancestor)
        requestedPaths.push(ancestor)
      }
    }
    void Promise.all(requestedPaths.map(async (directoryPath) => {
      const cached = cache.get(directoryPath)
      if (cached !== undefined) return cached
      let request = pending.get(directoryPath)
      if (request === undefined) {
        request = workspaces.listDirectory(directoryPath || undefined, controller.signal, sessionId)
        pending.set(directoryPath, request)
      }
      const next = await request.finally(() => {
        if (pending.get(directoryPath) === request) pending.delete(directoryPath)
      })
      if (!controller.signal.aborted) {
        if (directoryPath === '') cache.set('', next)
        cache.set(next.path, next)
      }
      return next
    })).then((levels) => {
      if (disposed) return
      const next = levels[0] as DirectoryListing
      setListing(next)
      setDirectories(Object.fromEntries(cache))
      setExpanded(previous => new Set([...previous, ...requestedPaths]))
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
    }
  }, [cwd, directory, requestedDirectory, sessionId, workspaces, directoryRevision, layout, previewOnly, changeVersion])

  useEffect(() => {
    if (folderEditorOpen) folderInputRef.current?.focus()
  }, [folderEditorOpen])

  const directoryIsActive = activeListing !== null && inside(activeListing.home, activeDirectory)
  const canCreateFolder =
    typeof workspaces.createDirectory === 'function' && directoryIsActive && !directoryLoading && !uploading
  const canUpload = uploadFile !== undefined && directoryIsActive && !directoryLoading && !folderCreating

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
    const scope = operationScope.current
    try {
      await workspaces.createDirectory(activeDirectory, name, sessionId)
      if (scope.signal.aborted) return
      setFolderEditorOpen(false)
      setFolderName('')
      setDirectoryRevision(value => value + 1)
    } catch (reason: unknown) {
      if (scope.signal.aborted) return
      setFolderError(reason instanceof Error ? reason.message : String(reason))
    } finally {
      if (!scope.signal.aborted) setFolderCreating(false)
    }
  }

  const uploadFiles = async (files: readonly UploadItem[], target = activeDirectory) => {
    if (!canUpload || files.length === 0) return
    setUploadError(null)
    uploads.enqueue(files.map(({ file, relativePath }) => ({
      name: relativePath,
      run: async (signal, progress) => {
        await uploadFile(uploadDirectory(target, relativePath), file, signal, progress)
        signal.throwIfAborted()
        completedUploads.current = true
      },
    })))
  }

  const uploadFromInput = (event: ChangeEvent<HTMLInputElement>) => {
    const input = event.currentTarget
    const files = Array.from(input.files ?? [])
    input.value = ''
    void uploadFiles(uploadItemsFromFiles(files))
  }

  const containsFiles = (event: ReactDragEvent<HTMLElement>): boolean =>
    Array.from(event.dataTransfer.types).includes('Files')

  const enterDropTarget = (event: ReactDragEvent<HTMLElement>) => {
    if (!containsFiles(event)) return
    event.preventDefault()
    event.stopPropagation()
    if (!canUpload) return
    dragDepthRef.current += 1
    setDropActive(true)
  }

  const leaveDropTarget = (event: ReactDragEvent<HTMLElement>) => {
    event.preventDefault()
    event.stopPropagation()
    if (!dropActive) return
    dragDepthRef.current = Math.max(0, dragDepthRef.current - 1)
    if (dragDepthRef.current === 0 || event.relatedTarget === null) setDropActive(false)
  }

  useEffect(() => {
    if (!dropActive) return
    const reset = (): void => { dragDepthRef.current = 0; setDropActive(false) }
    const leave = (event: globalThis.DragEvent): void => {
      if (event.relatedTarget === null && (event.target === document.documentElement || event.target === document.body
        || event.target === document
        || event.clientX <= 0 || event.clientY <= 0 || event.clientX >= window.innerWidth || event.clientY >= window.innerHeight)) reset()
    }
    const keydown = (event: globalThis.KeyboardEvent): void => { if (event.key === 'Escape') reset() }
    const visibility = (): void => { if (document.hidden) reset() }
    window.addEventListener('dragleave', leave, true)
    window.addEventListener('dragend', reset)
    window.addEventListener('drop', reset, true)
    window.addEventListener('blur', reset)
    window.addEventListener('pointermove', reset)
    window.addEventListener('pointerdown', reset)
    window.addEventListener('keydown', keydown)
    document.addEventListener('visibilitychange', visibility)
    return () => {
      window.removeEventListener('dragleave', leave, true)
      window.removeEventListener('dragend', reset)
      window.removeEventListener('drop', reset, true)
      window.removeEventListener('blur', reset)
      window.removeEventListener('pointermove', reset)
      window.removeEventListener('pointerdown', reset)
      window.removeEventListener('keydown', keydown)
      document.removeEventListener('visibilitychange', visibility)
    }
  }, [dropActive])

  const dropFiles = (event: ReactDragEvent<HTMLElement>, target = activeDirectory) => {
    if (!containsFiles(event)) return
    event.preventDefault()
    event.stopPropagation()
    dragDepthRef.current = 0
    setDropActive(false)
    const scope = operationScope.current
    if (canUpload) void uploadItemsFromDrop(event.dataTransfer).then(items => {
      if (!scope.signal.aborted) return uploadFiles(items, target)
    }).catch(reason => {
      if (!scope.signal.aborted) setUploadError(String(reason))
    })
  }

  const saveEditing = async (draft: string): Promise<void> => {
    if (saveFile === undefined || view?.encoding !== 'utf8' || saving) return
    setSaving(true)
    const scope = operationScope.current
    try {
      await saveFile(view.path, draft, view.content)
      if (scope.signal.aborted) return
      fileCache.current.delete(view.path)
      if (textDrafts.current.get(view.path) === draft) textDrafts.current.delete(view.path)
      setDirectoryRevision(value => value + 1)
      if (selectedPath.current !== view.path) return
      setView({ ...view, content: draft, size: new TextEncoder().encode(draft).byteLength })
    } finally {
      if (!scope.signal.aborted) setSaving(false)
    }
  }

  const submitEntryAction = async (event: FormEvent<HTMLFormElement>): Promise<void> => {
    event.preventDefault()
    if (entryAction === null || changeEntry === undefined || entryBusy) return
    if (entryAction.action === 'rename' && (!entryAction.name.trim() || entryAction.name === '.' || entryAction.name === '..' || /[/\\]/.test(entryAction.name))) {
      setEntryError(t('file.invalidFolderName'))
      return
    }
    setEntryBusy(true)
    setEntryError(null)
    const scope = operationScope.current
    try {
      await changeEntry(entryAction.path, entryAction.action, entryAction.name)
      if (scope.signal.aborted) return
      const currentPath = selectedPath.current
      if (currentPath !== undefined && inside(entryAction.path, currentPath)) {
        if (entryAction.action === 'trash') onCloseFile?.()
        else onOpenFile(`${parentPath(entryAction.path)}/${entryAction.name}${currentPath.slice(entryAction.path.length)}`)
      }
      if (inside(entryAction.path, activeDirectory)) openDirectory(parentPath(entryAction.path))
      setEntryAction(null)
      setDirectoryRevision(value => value + 1)
    } catch (reason) {
      if (scope.signal.aborted) return
      setEntryError(reason instanceof Error ? reason.message : String(reason))
    } finally {
      if (!scope.signal.aborted) setEntryBusy(false)
    }
  }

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
  const title = view === null ? (path === undefined ? activeDirectory : path) : view.path
  const displayTitle = relativePath(workspaceRoot, title)
  const rootMode = path === undefined
  const treeEntries = useMemo(() => {
    const rows: { entry: DirectoryListing['entries'][number]; depth: number }[] = []
    const needle = filter.toLocaleLowerCase()
    const addLevel = (level: DirectoryListing | undefined, depth: number, visited = new Set<string>()): void => {
      if (level === undefined) return
      const levelKey = level.path || '<root>'
      if (visited.has(levelKey)) return
      visited.add(levelKey)
      for (const entry of level.entries) {
        if (!needle || entry.name.toLocaleLowerCase().includes(needle)) rows.push({ entry, depth })
        if (entry.kind !== 'file' && expanded.has(entry.path)) addLevel(directories[entry.path], depth + 1, visited)
      }
    }
    addLevel(layout === 'workspace' ? directories[workspaceRoot ?? ''] ?? listing ?? undefined : listing ?? undefined, 0)
    return rows
  }, [directories, expanded, filter, layout, listing, workspaceRoot])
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
        <>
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
        <input ref={folderUploadRef} className={css.hiddenInput} type="file" multiple
          {...{ webkitdirectory: '' }} disabled={!canUpload} onChange={uploadFromInput} />
        </>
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
              setDirectoryRevision(value => value + 1)
            }}
          >
            <IconRefreshOutline16 />
          </button>
        </Tooltip>
        {listChanges !== undefined && onOpenChange !== undefined && (
          <FileChangesMenu listChanges={listChanges} manualChanges={manualChanges} onOpenChange={onOpenChange} revision={changeVersion}
            {...(compareFiles === undefined ? {} : { compareFiles })}
            files={treeEntries.filter(({ entry }) => entry.kind === 'file').map(({ entry }) => relativePath(workspaceRoot, entry.path))}
            currentPath={path === undefined ? undefined : relativePath(workspaceRoot, path)} scope={browserKey} t={t} />
        )}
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
        {uploadFile !== undefined && <Tooltip label={t('file.uploadFolder')} side="bottom">
          <button type="button" className={css.iconButton} aria-label={t('file.uploadFolder')}
            disabled={!canUpload} onClick={() => { folderUploadRef.current?.click() }}><IconFolderOpenOutline16 /></button>
        </Tooltip>}
        {changeEntry !== undefined && activeDirectory !== workspaceRoot && (
          <Tooltip label={t('file.trashFolder')} side="bottom" delayMs={400}>
            <button
              type="button"
              className={css.iconButton}
              aria-label={t('file.trashFolder')}
              disabled={entryBusy || !directoryIsActive || directoryLoading}
              onClick={() => {
                setEntryError(null)
                setEntryAction({ path: activeDirectory, action: 'trash', name: activeDirectory.split('/').at(-1) ?? activeDirectory })
              }}
            ><IconTrashOutline16 /></button>
          </Tooltip>
        )}
      </div>

      {layout === 'workspace' && (
        <input
          className={css.filter}
          aria-label={t('file.filter')}
          placeholder={t('file.filter')}
          value={filter}
          onChange={(event) => { setFilter(event.target.value) }}
        />
      )}

      {entryAction !== null && (
        <form className={css.entryForm} onSubmit={(event) => { void submitEntryAction(event) }}>
          {entryAction.action === 'rename' ? (
            <input
              className={css.newFolderInput}
              aria-label={t('file.rename')}
              value={entryAction.name}
              autoFocus
              disabled={entryBusy}
              onChange={(event) => { setEntryAction({ ...entryAction, name: event.target.value }) }}
            />
          ) : <span>{t('file.trashConfirm', { name: entryAction.name })}</span>}
          <button className={css.iconButton} type="submit" aria-label={t('file.confirmEntry')} disabled={entryBusy}>
            <IconCheckOutline16 />
          </button>
          <button className={css.iconButton} type="button" aria-label={t('file.cancelFolder')} disabled={entryBusy} onClick={() => { setEntryAction(null) }}>
            <IconCloseOutline16 />
          </button>
          {entryError !== null && <div className={css.newFolderError} role="alert">{entryError}</div>}
        </form>
      )}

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
      <UploadProgressList rows={uploads.rows} retry={uploads.retry} remove={uploads.remove} t={t} />

      {listing !== null && listing.crumbs.length > 0 && (
        <nav className={css.crumbs} aria-label={t('file.breadcrumbs')}>
          {listing.crumbs
            .filter(crumb => inside(workspaceRoot, crumb.path))
            .map(crumb => (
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
        {listing !== null && treeEntries.length > 0 && (
          <ul ref={entriesRef} className={css.entries} aria-label={t('file.entries')}>
            {treeEntries.map(({ entry, depth }, index) => {
              const file = entry.kind === 'file'
              return (
                <li className={css.entryItem} key={entry.path}
                  onDrop={event => { dropFiles(event, file ? parentPath(entry.path) : entry.path) }}>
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
                    style={{ paddingInlineStart: 6 + depth * 14 }}
                    aria-expanded={file ? undefined : expanded.has(entry.path)}
                    onKeyDown={(event) => {
                      handleEntryKeyDown(event, index, entriesRef.current)
                    }}
                    onClick={() => {
                      if (file) onOpenFile(entry.path)
                      else if (layout === 'workspace' && expanded.has(entry.path)) {
                        // A second click only collapses the branch. Keep the
                        // current directory stable; jumping to the parent
                        // made the explorer lose the user's location.
                        setExpanded((previous) => {
                          const next = new Set(previous)
                          next.delete(entry.path)
                          return next
                        })
                      } else openDirectory(entry.path)
                    }}
                  >
                    {file ? (
                      <>
                        <span className={css.entryMarker} aria-hidden />
                        <LinkIcon kind={classifyLinkPath(entry.path)} size={16} className={css.fileIcon} />
                      </>
                    ) : (
                      <>
                        <span className={css.entryMarker} style={{ transform: expanded.has(entry.path) ? 'rotate(90deg)' : undefined }}><IconChevronRightOutline14 /></span>
                        <IconFolderClose16 className={css.folderIcon} />
                      </>
                    )}
                    <span className={css.entryName}>{entry.name}</span>
                    {file && entry.size !== undefined && (
                      <span className={css.entrySize}>{formatBytes(entry.size)}</span>
                    )}
                  </button>
                  {(onReference !== undefined || changeEntry !== undefined || (file && downloadUrl !== undefined)) && (
                    <div className={css.entryActions}>
                      {onReference !== undefined && <Tooltip label={t('file.reference')} side="top">
                        <button type="button" className={css.iconButton} aria-label={t('file.referenceEntry', { name: entry.name })}
                          onClick={() => { onReference(entry.path, '', !file) }}>@</button>
                      </Tooltip>}
                      {file && downloadUrl !== undefined && (
                        <Tooltip label={t('file.download')} side="top" delayMs={400}>
                          <a className={css.iconButton} aria-label={t('file.downloadEntry', { name: entry.name })} href={downloadUrl(entry.path)} download={entry.name} target="_blank" rel="noopener noreferrer">
                            <IconDownloadOutline16 />
                          </a>
                        </Tooltip>
                      )}
                      {changeEntry !== undefined && <>
                        <Tooltip label={t('file.rename')} side="top" delayMs={400}>
                          <button type="button" className={css.iconButton} aria-label={t('file.renameEntry', { name: entry.name })} disabled={entryBusy} onClick={() => {
                            setEntryError(null)
                            setEntryAction({ path: entry.path, action: 'rename', name: entry.name })
                          }}><IconEditOutline16 /></button>
                        </Tooltip>
                        <Tooltip label={t('file.trash')} side="top" delayMs={400}>
                          <button type="button" className={css.iconButton} aria-label={t('file.trashEntry', { name: entry.name })} disabled={entryBusy} onClick={() => {
                            setEntryError(null)
                            setEntryAction({ path: entry.path, action: 'trash', name: entry.name })
                          }}><IconTrashOutline16 /></button>
                        </Tooltip>
                      </>}
                    </div>
                  )}
                </li>
              )
            })}
          </ul>
        )}
        {listing !== null && treeEntries.length === 0 && !directoryLoading && (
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
                setDirectoryRevision(value => value + 1)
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
            <Tooltip label={t('file.closePreview')} side="bottom" delayMs={400}>
              <button
                type="button"
                className={css.iconButton}
                aria-label={t('file.closePreview')}
                disabled={saving}
                onClick={onCloseFile}
              >
                <IconCloseOutline16 />
              </button>
            </Tooltip>
          )}
          <LinkIcon kind={classifyLinkPath(title)} size={16} className={css.viewerIcon} />
          <span className={css.viewerTitle} title={displayTitle}>
            {title.split(/[\\/]/).at(-1) ?? title}
          </span>
          <span className={css.meta} data-file-media-type={mediaType}>
            {view === null ? '' : formatBytes(view.size)}
          </span>
          {!loading && view?.encoding === 'utf8' && (
            <FilePreviewActions key={view.path} container={previewRef} path={view.path}
              content={view.content} markdown={isMarkdown}
              {...(onReference === undefined ? {} : { onReference })} t={t} />
          )}
          {(downloadUrl !== undefined || view !== null) && (
            <Tooltip label={t('file.download')} side="bottom" delayMs={400}>
              <a
                className={css.iconButton}
                aria-label={t('file.downloadEntry', { name: title.split(/[\\/]/).at(-1) ?? title })}
                href={downloadUrl !== undefined ? downloadUrl(path) : view !== null ? dataUrl(view) : undefined}
                download={title.split(/[\\/]/).at(-1) ?? title}
                target="_blank"
                rel="noopener noreferrer"
              ><IconDownloadOutline16 /></a>
            </Tooltip>
          )}
        </div>
      )}
      <div
        ref={previewRef}
        className={css.preview}
        data-workspace-root={rootMode || undefined}
        data-preview-kind={previewKind}
        data-editing={view?.encoding === 'utf8' || undefined}
      >
        {loading && <div className={css.status}>{t('file.loading')}</div>}
        {!loading && error !== null && <div className={css.error}>{error}</div>}
        {!loading && error === null && rootMode && (
          <div className={css.emptyPreview}>
            <IconFolderOpenOutline16 size={36} />
            <strong>{t('file.openTitle')}</strong>
            <span>{t('file.openHint')}</span>
          </div>
        )}
        {!loading && error === null && view?.encoding === 'utf8' && <Suspense fallback={<div className={css.status}>{t('file.loading')}</div>}>
          <WorkspaceTextEditor key={`${String(sessionId)}:${view.path}`} path={view.path} content={view.content}
            {...(textDrafts.current.has(view.path) ? { initialDraft: textDrafts.current.get(view.path)! } : {})}
            {...(saveFile === undefined ? {} : { onSave: saveEditing })}
            onDraftChange={content => {
              if (content === null) textDrafts.current.delete(view.path)
              else textDrafts.current.set(view.path, content)
            }} t={t} />
        </Suspense>}
        {!loading && error === null && view !== null && isPdf && <PdfPreview view={view} title={displayTitle} t={t} />}
        {!loading && error === null && view !== null && isImage && (
          <img className={css.image} src={dataUrl(view)} alt={displayTitle} />
        )}
        {!loading && error === null && view !== null && isPptx && (
          <PptxPreview sessionId={sessionId} workspaceRoot={previewOnly ? cwd : workspaceRoot}
            {...(attachmentId === undefined ? {} : { attachmentId })} view={view} title={displayTitle} t={t} />
        )}
        {!loading && error === null && view !== null && isDocx && (
          <DocxPreview sessionId={sessionId} workspaceRoot={previewOnly ? cwd : workspaceRoot}
            {...(attachmentId === undefined ? {} : { attachmentId })} view={view} title={displayTitle} t={t} />
        )}
        {!loading &&
          error === null &&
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
        if (!containsFiles(event)) return
        event.preventDefault()
        event.stopPropagation()
        event.dataTransfer.dropEffect = canUpload ? 'copy' : 'none'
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
      <div ref={layoutRef} className={css.layout} style={{ '--workspace-tree-width': `${treeWidth}%` } as CSSProperties}>
        {layout === 'workspace' ? (
          <>
            {browser}
            <div
              className={css.splitter}
              role="separator"
              aria-label={t('file.resizeTree')}
              aria-orientation="vertical"
              aria-valuemin={20}
              aria-valuemax={65}
              aria-valuenow={Math.round(treeWidth)}
              tabIndex={0}
              onKeyDown={(event) => {
                if (event.key !== 'ArrowLeft' && event.key !== 'ArrowRight') return
                event.preventDefault()
                onTreeWidthChange?.(Math.max(20, Math.min(65, treeWidth + (event.key === 'ArrowLeft' ? -2 : 2))))
              }}
              onPointerDown={(event) => {
                const element = layoutRef.current
                if (element === null) return
                const rect = element.getBoundingClientRect()
                splitDrag.current = { left: rect.left, width: rect.width, percent: treeWidth }
                event.currentTarget.setPointerCapture(event.pointerId)
                event.preventDefault()
              }}
              onPointerMove={(event) => {
                const drag = splitDrag.current
                if (drag === null) return
                drag.percent = Math.max(20, Math.min(65, (event.clientX - drag.left) / drag.width * 100))
                splitFrame.current ??= requestAnimationFrame(() => {
                  splitFrame.current = null
                  layoutRef.current?.style.setProperty('--workspace-tree-width', `${drag.percent}%`)
                })
              }}
              onPointerUp={(event) => {
                if (splitDrag.current === null) return
                if (splitFrame.current !== null) { cancelAnimationFrame(splitFrame.current); splitFrame.current = null }
                layoutRef.current?.style.setProperty('--workspace-tree-width', `${splitDrag.current.percent}%`)
                onTreeWidthChange?.(splitDrag.current.percent)
                splitDrag.current = null
                event.currentTarget.releasePointerCapture(event.pointerId)
              }}
              onPointerCancel={() => {
                splitDrag.current = null
                if (splitFrame.current !== null) { cancelAnimationFrame(splitFrame.current); splitFrame.current = null }
                layoutRef.current?.style.setProperty('--workspace-tree-width', `${treeWidth}%`)
              }}
            />
            {preview}
          </>
        ) : (
          <>
            {!previewOnly && browser}
            {preview}
          </>
        )}
      </div>
    </div>
  )
}
