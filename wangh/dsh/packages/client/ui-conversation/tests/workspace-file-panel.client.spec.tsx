// @vitest-environment jsdom
/** Native DSH workspace preview acceptance: text, PDF, image, folders, and errors. */
import { afterEach, describe, expect, it, vi } from 'vitest'
import { cleanup, fireEvent, render, screen } from '@testing-library/react'
import { bindSnapshotSelector, makeTranslate } from '@deepseek-ai/dsh-client-test-runtime'
import { zh as commonZh } from '@deepseek-ai/dsh-client-locale/src/locales/zh.ts'
import type {
  ConversationSnapshot,
  DirectoryListing,
  SessionId,
  SessionListState,
  WorkspaceListState,
  WorkspaceFileView,
} from '@deepseek-ai/dsh-client-runtime/client'
import {
  createSnapshotStore,
  EMPTY_CHAT_SNAPSHOT,
  EMPTY_CONVERSATION_VIEWS,
} from '@deepseek-ai/dsh-client-runtime/client'
import type { SessionProviderComponent } from '@deepseek-ai/dsh-client-ui-slots'
import { createChatStore } from '../src/client/stores.ts'
import { DetailsPanel } from '../src/client/skeleton/DetailsPanel.tsx'
import { WorkspaceFilePanel } from '../src/client/skeleton/WorkspaceFilePanel.tsx'
import { docxPreviewResult, requestDocxPreview } from '../src/client/skeleton/docx-preview-bridge.ts'
import { pptxPreviewResult, requestPptxPreview } from '../src/client/skeleton/pptx-preview-bridge.ts'
import { zh } from '../src/client/locales.ts'

const originalParent = Object.getOwnPropertyDescriptor(window, 'parent')
const originalExitFullscreen = Object.getOwnPropertyDescriptor(document, 'exitFullscreen')
afterEach(() => {
  cleanup()
  if (originalParent === undefined) delete (window as unknown as { parent?: Window }).parent
  else Object.defineProperty(window, 'parent', originalParent)
  if (originalExitFullscreen === undefined) delete (document as Document & { exitFullscreen?: () => Promise<void> }).exitFullscreen
  else Object.defineProperty(document, 'exitFullscreen', originalExitFullscreen)
})

const t = makeTranslate(zh, commonZh)
const SESSION = 'preview-session' as SessionId
const SessionProviderStub: SessionProviderComponent = ({ children }) => children(SESSION)
const useSessions = bindSnapshotSelector(
  createSnapshotStore<SessionListState>({
    ids: [SESSION],
    byId: {
      [SESSION]: {
        id: SESSION,
        displayTitle: 'Preview',
        cwd: '/workspace',
        running: false,
        blank: false,
        updatedAt: 1,
      },
    },
    current: SESSION,
    phase: 'ready',
    subagentsByParent: {},
    jobsBySession: {},
    currentAddress: undefined,
  }),
)

function listing(path: string): DirectoryListing {
  return {
    path,
    home: '/workspace',
    crumbs: [
      { name: 'workspace', path: '/workspace', hidden: false },
      ...(path === '/workspace' ? [] : [{ name: path.split('/').at(-1) ?? path, path, hidden: false }]),
    ],
    entries: [
      { name: 'src', path: `${path}/src`, hidden: false },
      { name: 'docs', path: `${path}/docs`, hidden: false },
    ],
    truncated: false,
  }
}

function workspaces(
  view: WorkspaceFileView | Error,
  directories = listing('/workspace'),
  createDirectory?: (path: string, name: string, sessionId?: SessionId) => Promise<string>,
) {
  return {
    readFile: vi.fn(async () => {
      if (view instanceof Error) throw view
      return view
    }),
    listDirectory: vi.fn(async () => directories),
    ...(createDirectory === undefined ? {} : { createDirectory }),
  }
}

const noopOpenFile = () => undefined

function conversationSnapshot(): ConversationSnapshot {
  return {
    sessionId: SESSION,
    views: EMPTY_CONVERSATION_VIEWS,
    chat: EMPTY_CHAT_SNAPSHOT,
    nodes: [],
    turnTimings: new Map(),
    turnEnds: new Map(),
    partial: null,
    runningCalls: [],
    pending: [],
    queue: [],
    running: false,
    composerPhase: 'active',
    removed: false,
    openState: 'open',
    openError: null,
    hasMore: false,
    loadingOlder: false,
    promptError: null,
    blank: false,
    subagent: null,
    lastAgentError: null,
  }
}

describe('WorkspaceFilePanel', () => {
  it('renders a correlated DOCX document returned by the WangH preview host', async () => {
    const postMessage = vi.fn()
    const parent = { postMessage } as unknown as Window
    Object.defineProperty(window, 'parent', { configurable: true, value: parent })
    const fs = workspaces({
      path: '/workspace/docs/brief.docx',
      mediaType: 'application/vnd.openxmlformats-officedocument.wordprocessingml.document',
      encoding: 'base64',
      content: 'AQID',
      size: 3,
    })
    render(
      <WorkspaceFilePanel
        sessionId={SESSION}
        cwd="/workspace"
        path="/workspace/docs/brief.docx"
        workspaces={fs}
        onOpenFile={noopOpenFile}
        t={t}
      />,
    )

    await vi.waitFor(() => {
      expect(postMessage).toHaveBeenCalledOnce()
    })
    const message = postMessage.mock.calls[0]?.[0] as {
      requestId: string
      sessionId: string
      path: string
    }
    expect(message).toMatchObject({
      type: 'wangh:dsh:docx-preview-request',
      sessionId: String(SESSION),
      path: '/workspace/docs/brief.docx',
    })
    window.dispatchEvent(
      new MessageEvent('message', {
        origin: window.location.origin,
        source: parent,
        data: {
          type: 'wangh:dsh:docx-preview-result',
          requestId: message.requestId,
          sessionId: message.sessionId,
          path: message.path,
          ok: true,
          html: '<h1>Quarterly brief</h1><p>Ready</p>',
        },
      }),
    )

    expect(await screen.findByRole('heading', { name: 'Quarterly brief' })).toBeTruthy()
    expect(document.querySelector('[data-docx-preview]')).not.toBeNull()
    expect(screen.getByLabelText('下载文件').getAttribute('download')).toBe('brief.docx')
  })

  it('correlates DOCX preview results to the active request', () => {
    const postMessage = vi.fn()
    const parent = { postMessage } as unknown as Window
    Object.defineProperty(window, 'parent', { configurable: true, value: parent })
    const request = requestDocxPreview({
      sessionId: String(SESSION),
      workspaceRoot: '/workspace',
      path: '/workspace/docs/brief.docx',
      content: 'AQID',
    })
    const response = {
      type: 'wangh:dsh:docx-preview-result',
      ...request.address,
      ok: true,
      html: '<p>Ready</p>',
    }
    expect(
      docxPreviewResult(
        { origin: request.origin, source: parent, data: response },
        request.address,
        parent,
        request.origin,
      ),
    ).toEqual({ ...request.address, ok: true, html: '<p>Ready</p>' })
    expect(
      docxPreviewResult(
        { origin: request.origin, source: parent, data: { ...response, path: '/workspace/docs/other.docx' } },
        request.address,
        parent,
        request.origin,
      ),
    ).toBeNull()
  })

  it('renders correlated PPTX slides returned by the same-origin Host bridge', async () => {
    const postMessage = vi.fn()
    const parent = { postMessage } as unknown as Window
    Object.defineProperty(window, 'parent', { configurable: true, value: parent })
    const fs = workspaces({
      path: '/workspace/slides/demo.pptx',
      mediaType: 'application/vnd.openxmlformats-officedocument.presentationml.presentation',
      encoding: 'base64',
      content: 'AQID',
      size: 3,
    })
    render(
      <WorkspaceFilePanel
        sessionId={SESSION}
        cwd="/workspace"
        path="/workspace/slides/demo.pptx"
        workspaces={fs}
        onOpenFile={noopOpenFile}
        t={t}
      />,
    )

    await vi.waitFor(() => {
      expect(postMessage).toHaveBeenCalledOnce()
    })
    const message = postMessage.mock.calls[0]?.[0] as {
      requestId: string
      sessionId: string
      path: string
      buffer: ArrayBuffer
    }
    expect(message).toMatchObject({
      type: 'wangh:dsh:pptx-preview-request',
      sessionId: String(SESSION),
      path: '/workspace/slides/demo.pptx',
      workspaceRoot: '/workspace',
    })
    expect(message.buffer.byteLength).toBe(3)
    window.dispatchEvent(
      new MessageEvent('message', {
        origin: window.location.origin,
        source: parent,
        data: {
          type: 'wangh:dsh:pptx-preview-result',
          requestId: message.requestId,
          sessionId: message.sessionId,
          path: message.path,
          ok: true,
          slides: ['data:image/png;base64,c2xpZGUtMQ==', 'data:image/png;base64,c2xpZGUtMg=='],
          width: 960,
          height: 540,
        },
      }),
    )

    const first = await screen.findByAltText('第 1 页')
    expect(first.getAttribute('src')).toBe('data:image/png;base64,c2xpZGUtMQ==')
    fireEvent.click(screen.getByRole('button', { name: '下一页' }))
    expect((await screen.findByAltText('第 2 页')).getAttribute('src')).toBe('data:image/png;base64,c2xpZGUtMg==')
    expect(document.querySelector('[data-pptx-preview]')).not.toBeNull()
  })

  it('ignores PPTX responses from a stale frame or another file request', () => {
    const parent = { postMessage: vi.fn() } as unknown as Window
    Object.defineProperty(window, 'parent', { configurable: true, value: parent })
    const request = requestPptxPreview({
      sessionId: String(SESSION),
      workspaceRoot: '/workspace',
      path: '/workspace/slides/demo.pptx',
      content: 'AQID',
    })
    const response = {
      type: 'wangh:dsh:pptx-preview-result',
      ...request.address,
      ok: true,
      slides: ['data:image/png;base64,c2xpZGU='],
      width: 960,
      height: 540,
    }
    expect(
      pptxPreviewResult(
        { origin: window.location.origin, source: {} as Window, data: response },
        request.address,
        parent,
        window.location.origin,
      ),
    ).toBeNull()
    expect(
      pptxPreviewResult(
        { origin: window.location.origin, source: parent, data: { ...response, path: '/workspace/other.pptx' } },
        request.address,
        parent,
        window.location.origin,
      ),
    ).toBeNull()
  })

  it('opens files inside the resident Workspace drawer', async () => {
    const directories = listing('/workspace')
    directories.entries = [{ name: 'main.ts', path: '/workspace/main.ts', hidden: false, kind: 'file', size: 9 }]
    const fs = workspaces(
      {
        path: '/workspace/main.ts',
        mediaType: 'text/typescript',
        encoding: 'utf8',
        content: 'export {}',
        size: 9,
      },
      directories,
    )
    const chat = createChatStore().create()
    chat.actions.setDetailsMode('workspace')
    const workspaceList = createSnapshotStore<WorkspaceListState>({
      items: [],
      archivedSessionIds: [],
      state: 'idle',
      phase: 'ready',
      error: null,
      baselinesReady: true,
      recentWorkspaceId: undefined,
    })
    const snapshot = conversationSnapshot()
    render(
      <DetailsPanel
        SessionProvider={SessionProviderStub}
        renderSlot={() => null}
        sessionId={SESSION}
        useSession={bindSnapshotSelector({
          getSnapshot: () => snapshot,
          subscribe: () => () => {},
        })}
        useSessions={useSessions}
        useWorkspaces={bindSnapshotSelector(workspaceList)}
        useProjection={() => undefined}
        useInput={() => {
          throw new Error('unused')
        }}
        inputActions={{
          setDraft: () => {},
          addImages: () => true,
          removeImage: () => {},
          pruneImages: () => {},
          submit: () => {},
        }}
        useStore={bindSnapshotSelector(chat)}
        actions={chat.actions}
        closeDetails={vi.fn()}
        workspaces={fs}
        useWorkspaceBinding={bindSnapshotSelector(
          createSnapshotStore({
            projectId: null,
            root: '/workspace',
            locked: false,
            folders: [],
          }),
        )}
        t={t}
      />,
    )

    expect(screen.queryByRole('combobox', { name: '选择工作区' })).toBeNull()
    fireEvent.click(await screen.findByRole('button', { name: /main\.ts/ }))
    await vi.waitFor(() => {
      expect(fs.listDirectory).toHaveBeenCalledWith('/workspace', expect.any(AbortSignal), SESSION)
      expect(fs.readFile).toHaveBeenCalledWith(SESSION, '/workspace/main.ts', expect.any(AbortSignal))
      expect(document.querySelector('[data-read]')?.textContent).toContain('export {}')
    })
  })

  it('starts at the session workspace root without reading a file', async () => {
    const directories = listing('/workspace')
    directories.entries = [
      { name: 'docs', path: '/workspace/docs', hidden: false, kind: 'directory' },
      { name: 'readme.md', path: '/workspace/readme.md', hidden: false, kind: 'file', size: 12 },
    ]
    const fs = workspaces(new Error('readFile must not be called'), directories)
    const openFile = vi.fn()
    render(<WorkspaceFilePanel sessionId={SESSION} cwd="/workspace" workspaces={fs} onOpenFile={openFile} t={t} />)

    const file = await screen.findByRole('button', { name: /readme\.md/ })
    expect(screen.getByRole('list', { name: '工作区文件和文件夹' })).toBeTruthy()
    expect(screen.getByRole('button', { name: 'workspace' })).toBeTruthy()
    expect(fs.readFile).not.toHaveBeenCalled()
    expect(fs.listDirectory).toHaveBeenCalledWith(undefined, expect.any(AbortSignal), SESSION)
    file.click()
    expect(openFile).toHaveBeenCalledWith('/workspace/readme.md')
  })

  it('renders UTF-8 source through the line-numbered DSH ReadBlock and loads parent folders', async () => {
    const fs = workspaces({
      path: '/workspace/src/main.ts',
      mediaType: 'text/typescript',
      encoding: 'utf8',
      content: 'const answer = 42\nreturn answer',
      size: 31,
    })
    render(
      <WorkspaceFilePanel
        sessionId={SESSION}
        cwd="/workspace"
        path="/workspace/src/main.ts"
        workspaces={fs}
        onOpenFile={noopOpenFile}
        t={t}
      />,
    )

    await vi.waitFor(() => {
      const content = document.querySelectorAll('[class*="_content_"]')
      expect([...content].some((node) => node.textContent?.includes('const answer = 42'))).toBe(true)
    })
    expect(screen.getByText('/src/main.ts')).toBeTruthy()
    expect(screen.getByText('main.ts')).toBeTruthy()
    expect(screen.getByText('src')).toBeTruthy()
    expect(fs.readFile).toHaveBeenCalledWith(SESSION, '/workspace/src/main.ts', expect.any(AbortSignal))
    expect(fs.listDirectory).toHaveBeenCalledWith('/workspace/src', expect.any(AbortSignal), SESSION)
  })

  it('renders Markdown files as documents in the right-side viewer', async () => {
    const fs = workspaces({
      path: '/workspace/README.md',
      mediaType: 'text/markdown',
      encoding: 'utf8',
      content: '# Release notes\n\n**Ready**',
      size: 27,
    })
    render(
      <WorkspaceFilePanel
        sessionId={SESSION}
        cwd="/workspace"
        path="/workspace/README.md"
        workspaces={fs}
        onOpenFile={noopOpenFile}
        t={t}
      />,
    )

    expect(await screen.findByRole('heading', { name: 'Release notes' })).toBeTruthy()
    expect(screen.getByText('Ready').tagName).toBe('STRONG')
    expect(document.querySelector('[data-preview-kind="markdown"]')).not.toBeNull()
    expect(document.querySelector('[data-markdown-preview]')).not.toBeNull()
  })

  it('previews HTML in a sandbox and keeps source inspection available', async () => {
    const source = '<!doctype html><html><body><h1>Workspace report</h1></body></html>'
    const fs = workspaces({
      path: '/workspace/report.html',
      mediaType: 'text/html',
      encoding: 'utf8',
      content: source,
      size: source.length,
    })
    render(
      <WorkspaceFilePanel
        sessionId={SESSION}
        cwd="/workspace"
        path="/workspace/report.html"
        workspaces={fs}
        onOpenFile={noopOpenFile}
        layout="workspace"
        t={t}
      />,
    )

    await screen.findByRole('tab', { name: '预览' })
    const frame = document.querySelector<HTMLIFrameElement>('[data-html-preview] iframe')!
    expect(frame.getAttribute('sandbox')).toBe('allow-scripts')
    expect(frame.srcdoc).toBe(source)
    fireEvent.click(screen.getByRole('tab', { name: '源代码' }))
    expect(document.querySelector('[data-read-surface="editor"]')?.textContent).toContain('Workspace report')
  })

  it('places the file tree before the viewer in the full Workspace surface', async () => {
    const fs = workspaces(new Error('readFile must not be called'))
    render(
      <WorkspaceFilePanel
        sessionId={SESSION}
        cwd="/workspace"
        workspaces={fs}
        onOpenFile={noopOpenFile}
        layout="workspace"
        t={t}
      />,
    )

    await screen.findByText('打开文件')
    const layout = document.querySelector('[data-workspace-file-panel]')?.lastElementChild
    expect(layout?.firstElementChild?.tagName).toBe('ASIDE')
    expect(layout?.lastElementChild?.tagName).toBe('SECTION')
    expect(screen.getByText('从工作区文件树中选择一个文件')).toBeTruthy()
  })

  it('uses the full-height DSH editor presentation in the Workspace layout', async () => {
    const fs = workspaces({
      path: '/workspace/src/main.ts',
      mediaType: 'text/typescript',
      encoding: 'utf8',
      content: 'const answer = 42',
      size: 17,
    })
    render(
      <WorkspaceFilePanel
        sessionId={SESSION}
        cwd="/workspace"
        path="/workspace/src/main.ts"
        workspaces={fs}
        onOpenFile={noopOpenFile}
        layout="workspace"
        t={t}
      />,
    )

    await vi.waitFor(() => {
      expect(document.querySelector('[data-read-surface="editor"]')?.textContent).toContain('const answer = 42')
    })
    expect(document.querySelector('[data-preview-kind="code"]')).not.toBeNull()
    expect(screen.queryByRole('button', { name: /展开其余/u })).toBeNull()
  })

  it('starts at an explicitly requested Workspace directory without decoding it as a file', async () => {
    const directories = listing('/workspace/docs')
    const fs = workspaces(new Error('readFile must not be called'), directories)
    render(
      <WorkspaceFilePanel
        sessionId={SESSION}
        cwd="/workspace"
        initialDirectory="/workspace/docs"
        workspaces={fs}
        onOpenFile={noopOpenFile}
        layout="workspace"
        t={t}
      />,
    )

    await vi.waitFor(() => {
      expect(fs.listDirectory).toHaveBeenCalledWith('/workspace/docs', expect.any(AbortSignal), SESSION)
    })
    expect(fs.readFile).not.toHaveBeenCalled()
  })

  it('uses the native DSH PDF surface with browser controls and download', async () => {
    const fs = workspaces({
      path: '/workspace/docs/report.pdf',
      mediaType: 'application/pdf',
      encoding: 'base64',
      content: 'JVBERi0xLjc=',
      size: 8,
    })
    render(
      <WorkspaceFilePanel
        sessionId={SESSION}
        cwd="/workspace"
        path="/workspace/docs/report.pdf"
        workspaces={fs}
        onOpenFile={noopOpenFile}
        t={t}
      />,
    )

    await vi.waitFor(() => {
      expect(document.querySelector('iframe')).not.toBeNull()
    })
    const frame = document.querySelector('iframe')!
    expect(frame.title).toBe('/docs/report.pdf')
    expect(frame.getAttribute('src')).toMatch(
      /(?:data:application\/pdf;base64,JVBERi0xLjc=|blob:[^#]+)#toolbar=1&navpanes=0&view=FitH/,
    )
    expect(document.querySelector('[data-pdf-preview]')).not.toBeNull()
    expect(screen.getByLabelText('下载文件').getAttribute('download')).toBe('report.pdf')
  })

  it('enters and exits document fullscreen and returns to the workspace explorer', async () => {
    const fs = workspaces({
      path: '/workspace/docs/report.pdf',
      mediaType: 'application/pdf',
      encoding: 'base64',
      content: 'JVBERi0xLjc=',
      size: 8,
    })
    const onCloseFile = vi.fn()
    render(
      <WorkspaceFilePanel
        sessionId={SESSION}
        cwd="/workspace"
        path="/workspace/docs/report.pdf"
        workspaces={fs}
        onOpenFile={noopOpenFile}
        onCloseFile={onCloseFile}
        layout="workspace"
        t={t}
      />,
    )

    const preview = await vi.waitFor(() => {
      const element = document.querySelector<HTMLDivElement>('[data-pdf-preview]')
      expect(element).not.toBeNull()
      return element!
    })
    const requestFullscreen = vi.fn(async () => undefined)
    const exitFullscreen = vi.fn(async () => undefined)
    Object.defineProperty(preview, 'requestFullscreen', { configurable: true, value: requestFullscreen })
    Object.defineProperty(document, 'exitFullscreen', { configurable: true, value: exitFullscreen })

    fireEvent.click(screen.getByLabelText('全屏预览'))
    expect(requestFullscreen).toHaveBeenCalledOnce()
    fireEvent.click(screen.getByLabelText('退出全屏'))
    expect(exitFullscreen).toHaveBeenCalledOnce()
    fireEvent.click(screen.getByLabelText('返回文件列表'))
    expect(onCloseFile).toHaveBeenCalledOnce()
  })

  it('accepts legacy media_type payloads and MIME parameters for PDF routing', async () => {
    const fs = workspaces({
      path: '/workspace/docs/legacy-report.bin',
      mediaType: 'application/octet-stream',
      encoding: 'base64',
      content: 'JVBERi0xLjc=',
      size: 8,
      // WangH's first relay used snake_case; keep this compatibility at the
      // boundary while DSH continues to expose its canonical mediaType field.
      media_type: 'Application/PDF; charset=binary',
    } as WorkspaceFileView & { media_type: string })
    render(
      <WorkspaceFilePanel
        sessionId={SESSION}
        cwd="/workspace"
        path="/workspace/docs/legacy-report.bin"
        workspaces={fs}
        onOpenFile={noopOpenFile}
        t={t}
      />,
    )

    await vi.waitFor(() => {
      expect(document.querySelector('iframe')).not.toBeNull()
    })
    expect(document.querySelector('[data-pdf-preview]')).not.toBeNull()
    expect(document.querySelector('[data-file-media-type]')?.getAttribute('data-file-media-type')).toBe(
      'application/pdf',
    )
  })

  it('uses a data URL image preview and retains the native file title', async () => {
    const fs = workspaces({
      path: '/workspace/assets/diagram.png',
      mediaType: 'application/octet-stream',
      encoding: 'base64',
      content: 'iVBORw0KGgo=',
      size: 8,
    })
    render(
      <WorkspaceFilePanel
        sessionId={SESSION}
        cwd="/workspace"
        path="/workspace/assets/diagram.png"
        workspaces={fs}
        onOpenFile={noopOpenFile}
        t={t}
      />,
    )

    const image = await screen.findByAltText('/assets/diagram.png')
    expect(image.getAttribute('src')).toBe('data:image/png;base64,iVBORw0KGgo=')
  })

  it('shows a typed read failure without leaving a loading state', async () => {
    const fs = workspaces(new Error('workspace file read failed: file-not-found'))
    render(
      <WorkspaceFilePanel
        sessionId={SESSION}
        cwd="/workspace"
        path="/workspace/missing.txt"
        workspaces={fs}
        onOpenFile={noopOpenFile}
        t={t}
      />,
    )

    expect(await screen.findByText('workspace file read failed: file-not-found')).toBeTruthy()
    expect(screen.queryByText('载入文件…')).toBeNull()
  })

  it('rejects a direct file target outside a known workspace root before reading it', async () => {
    const fs = workspaces({
      path: '/other/secret.txt',
      mediaType: 'text/plain',
      encoding: 'utf8',
      content: 'secret',
      size: 6,
    })
    render(
      <WorkspaceFilePanel
        sessionId={SESSION}
        cwd="/workspace"
        path="/other/secret.txt"
        workspaces={fs}
        onOpenFile={noopOpenFile}
        t={t}
      />,
    )

    expect(await screen.findByText('只能查看当前对话工作区内的文件')).toBeTruthy()
    expect(fs.readFile).not.toHaveBeenCalled()
  })

  it('surfaces the Host rejection for a file outside the session workspace', async () => {
    const fs = {
      readFile: vi.fn(async () => {
        throw new Error('file access is limited to the current conversation workspace')
      }),
      listDirectory: vi.fn(async () => {
        throw new Error('directory access is limited to the current conversation workspace')
      }),
    }
    render(
      <WorkspaceFilePanel
        sessionId={SESSION}
        cwd={undefined}
        path="/other/secret.txt"
        workspaces={fs}
        onOpenFile={noopOpenFile}
        t={t}
      />,
    )
    expect(await screen.findByText('file access is limited to the current conversation workspace')).toBeTruthy()
    await vi.waitFor(() => {
      expect(fs.listDirectory).toHaveBeenCalledWith('/other', expect.any(AbortSignal), SESSION)
    })
  })

  it('opens regular files from the session-scoped workspace listing in the same details store', async () => {
    const directories = listing('/workspace/src')
    directories.entries = [
      { name: 'components', path: '/workspace/src/components', hidden: false, kind: 'directory' },
      { name: 'main.ts', path: '/workspace/src/main.ts', hidden: false, kind: 'file', size: 31 },
    ]
    const fs = workspaces(
      {
        path: '/workspace/src/readme.md',
        mediaType: 'text/markdown',
        encoding: 'utf8',
        content: '# Read me',
        size: 9,
      },
      directories,
    )
    const openFile = vi.fn()
    render(
      <WorkspaceFilePanel
        sessionId={SESSION}
        cwd="/workspace"
        path="/workspace/src/readme.md"
        workspaces={fs}
        onOpenFile={openFile}
        t={t}
      />,
    )

    const row = await screen.findByRole('button', { name: /main\.ts/ })
    row.click()
    expect(openFile).toHaveBeenCalledWith('/workspace/src/main.ts')
    expect(fs.listDirectory).toHaveBeenCalledWith('/workspace/src', expect.any(AbortSignal), SESSION)
  })

  it('keeps the selected file highlighted, opens folders, and reports empty or bounded levels', async () => {
    const directories = listing('/workspace/src')
    directories.entries = [
      { name: 'components', path: '/workspace/src/components', hidden: false, kind: 'directory' },
      { name: 'readme.md', path: '/workspace/src/readme.md', hidden: false, kind: 'file', size: 9 },
    ]
    const fs = workspaces(
      {
        path: '/workspace/src/readme.md',
        mediaType: 'text/markdown',
        encoding: 'utf8',
        content: '# Read me',
        size: 9,
      },
      directories,
    )
    render(
      <WorkspaceFilePanel
        sessionId={SESSION}
        cwd="/workspace"
        path="/workspace/src/readme.md"
        workspaces={fs}
        onOpenFile={vi.fn()}
        t={t}
      />,
    )
    const selected = await screen.findByRole('button', { name: /readme\.md/ })
    expect(selected.getAttribute('data-active')).toBe('')
    const folder = screen.getByRole('button', { name: /components/ })
    folder.click()
    await vi.waitFor(() => {
      expect(fs.listDirectory).toHaveBeenCalledWith('/workspace/src/components', expect.any(AbortSignal), SESSION)
    })

    cleanup()
    const empty = listing('/workspace/empty')
    empty.entries = []
    const emptyFs = workspaces(
      {
        path: '/workspace/empty/empty.txt',
        mediaType: 'text/plain',
        encoding: 'utf8',
        content: '',
        size: 0,
      },
      empty,
    )
    render(
      <WorkspaceFilePanel
        sessionId={SESSION}
        cwd="/workspace"
        path="/workspace/empty/empty.txt"
        workspaces={emptyFs}
        onOpenFile={vi.fn()}
        t={t}
      />,
    )
    expect(await screen.findByText('此文件夹为空')).toBeTruthy()

    cleanup()
    const bounded = listing('/workspace/large')
    bounded.truncated = true
    const boundedFs = workspaces(
      {
        path: '/workspace/large/file.txt',
        mediaType: 'text/plain',
        encoding: 'utf8',
        content: 'x',
        size: 1,
      },
      bounded,
    )
    render(
      <WorkspaceFilePanel
        sessionId={SESSION}
        cwd="/workspace"
        path="/workspace/large/file.txt"
        workspaces={boundedFs}
        onOpenFile={vi.fn()}
        t={t}
      />,
    )
    expect(await screen.findByText('文件夹内容过多，仅显示前 1000 项')).toBeTruthy()
  })

  it('keeps file-list keyboard navigation bounded with Home and End', async () => {
    const directories = listing('/workspace')
    directories.entries = [
      { name: 'a.txt', path: '/workspace/a.txt', hidden: false, kind: 'file', size: 1 },
      { name: 'b.txt', path: '/workspace/b.txt', hidden: false, kind: 'file', size: 1 },
    ]
    const fs = workspaces(
      {
        path: '/workspace/a.txt',
        mediaType: 'text/plain',
        encoding: 'utf8',
        content: 'a',
        size: 1,
      },
      directories,
    )
    render(
      <WorkspaceFilePanel
        sessionId={SESSION}
        cwd="/workspace"
        path="/workspace/a.txt"
        workspaces={fs}
        onOpenFile={noopOpenFile}
        t={t}
      />,
    )

    const first = await screen.findByRole('button', { name: /a\.txt/ })
    const second = screen.getByRole('button', { name: /b\.txt/ })
    second.focus()
    fireEvent.keyDown(second, { key: 'Home' })
    expect(document.activeElement).toBe(first)
    fireEvent.keyDown(first, { key: 'End' })
    expect(document.activeElement).toBe(second)
  })

  it('creates a child folder through the native DSH workspace capability and refreshes the listing', async () => {
    const directories = listing('/workspace')
    directories.entries = []
    const createDirectory = vi.fn(async (path: string, name: string, sessionId?: SessionId) => {
      expect(sessionId).toBe(SESSION)
      return `${path}/${name}`
    })
    const fs = workspaces(
      {
        path: '/workspace/readme.md',
        mediaType: 'text/plain',
        encoding: 'utf8',
        content: 'read me',
        size: 7,
      },
      directories,
      createDirectory,
    )
    render(
      <WorkspaceFilePanel
        sessionId={SESSION}
        cwd="/workspace"
        path="/workspace/readme.md"
        workspaces={fs}
        onOpenFile={noopOpenFile}
        t={t}
      />,
    )

    fireEvent.click(await screen.findByRole('button', { name: '新建文件夹' }))
    const input = screen.getByPlaceholderText('文件夹名称')
    fireEvent.change(input, { target: { value: ' reports ' } })
    fireEvent.click(screen.getByRole('button', { name: '创建文件夹' }))

    await vi.waitFor(() => {
      expect(createDirectory).toHaveBeenCalledWith('/workspace', 'reports', SESSION)
      expect(fs.listDirectory).toHaveBeenCalledTimes(2)
    })
    expect(screen.queryByPlaceholderText('文件夹名称')).toBeNull()
  })

  it('refreshes the active folder without changing the Workspace selection', async () => {
    const root = listing('/workspace')
    const fs = workspaces(
      {
        path: '/workspace/readme.md',
        mediaType: 'text/plain',
        encoding: 'utf8',
        content: 'read me',
        size: 7,
      },
      root,
    )
    render(<WorkspaceFilePanel sessionId={SESSION} cwd="/workspace" workspaces={fs} onOpenFile={noopOpenFile} t={t} />)

    const refresh = await screen.findByRole('button', { name: '刷新文件夹' })
    fireEvent.click(refresh)

    await vi.waitFor(() => {
      expect(fs.listDirectory).toHaveBeenCalledTimes(2)
    })
    expect(fs.listDirectory).toHaveBeenLastCalledWith(undefined, expect.any(AbortSignal), SESSION)
  })

  it('uploads browser files into the selected folder and refreshes that folder', async () => {
    const root = listing('/workspace')
    root.entries = [{ name: 'reports', path: '/workspace/reports', hidden: false, kind: 'directory' }]
    const reports = listing('/workspace/reports')
    reports.entries = []
    const fs = {
      readFile: vi.fn(async () => {
        throw new Error('readFile must not be called')
      }),
      listDirectory: vi.fn(async (path?: string) => (path === '/workspace/reports' ? reports : root)),
    }
    const uploadFile = vi.fn(async () => 'reports/report.txt')
    render(
      <WorkspaceFilePanel
        sessionId={SESSION}
        cwd="/workspace"
        workspaces={fs}
        uploadFile={uploadFile}
        onOpenFile={noopOpenFile}
        t={t}
      />,
    )

    fireEvent.click(await screen.findByRole('button', { name: /reports/ }))
    await vi.waitFor(() => {
      expect(fs.listDirectory).toHaveBeenCalledWith('/workspace/reports', expect.any(AbortSignal), SESSION)
    })

    const file = new File(['quarterly'], 'report.txt', { type: 'text/plain' })
    const uploadButton = screen.getByRole('button', { name: '上传文件' })
    await vi.waitFor(() => {
      expect(uploadButton.hasAttribute('disabled')).toBe(false)
    })
    fireEvent.click(uploadButton)
    const input = document.querySelector<HTMLInputElement>('input[type="file"]')
    expect(input).not.toBeNull()
    fireEvent.change(input as HTMLInputElement, { target: { files: [file] } })

    await vi.waitFor(() => {
      expect(uploadFile).toHaveBeenCalledWith('/workspace/reports', file)
      expect(fs.listDirectory.mock.calls.filter(([path]) => path === '/workspace/reports')).toHaveLength(2)
    })
  })

  it('uploads files dropped anywhere in the active Workspace drawer', async () => {
    const root = listing('/workspace')
    root.entries = []
    const fs = {
      readFile: vi.fn(async () => {
        throw new Error('readFile must not be called')
      }),
      listDirectory: vi.fn(async () => root),
    }
    const uploadFile = vi.fn(async () => 'brief.pdf')
    render(
      <WorkspaceFilePanel
        sessionId={SESSION}
        cwd="/workspace"
        workspaces={fs}
        uploadFile={uploadFile}
        onOpenFile={noopOpenFile}
        t={t}
      />,
    )

    const viewer = await screen.findByLabelText('文件预览')
    await screen.findByText('此文件夹为空')
    const file = new File(['brief'], 'brief.pdf', { type: 'application/pdf' })
    const transfer = { types: ['Files'], files: [file], dropEffect: 'none' }

    fireEvent.dragEnter(viewer, { dataTransfer: transfer })
    expect(screen.getByText('上传到当前文件夹')).toBeTruthy()
    fireEvent.dragOver(viewer, { dataTransfer: transfer })
    expect(transfer.dropEffect).toBe('copy')
    fireEvent.drop(viewer, { dataTransfer: transfer })

    await vi.waitFor(() => {
      expect(uploadFile).toHaveBeenCalledWith('/workspace', file)
      expect(fs.listDirectory).toHaveBeenCalledTimes(2)
    })
    expect(screen.queryByText('上传到当前文件夹')).toBeNull()
  })

  it('uses the Host listing root instead of a stale session cwd for uploads', async () => {
    const root = listing('/home/user/workspace/.wangh/chats/private-chat')
    root.home = root.path
    root.crumbs = [{ name: 'private-chat', path: root.path, hidden: false }]
    root.entries = []
    const fs = {
      readFile: vi.fn(async () => {
        throw new Error('readFile must not be called')
      }),
      listDirectory: vi.fn(async (path?: string) => {
        if (path !== undefined) throw new Error('stale session cwd must not be requested')
        return root
      }),
    }
    const uploadFile = vi.fn(async () => 'draft.txt')
    render(
      <WorkspaceFilePanel
        sessionId={SESSION}
        cwd="/workspace/stale-session"
        workspaces={fs}
        uploadFile={uploadFile}
        onOpenFile={noopOpenFile}
        t={t}
      />,
    )

    const uploadButton = await screen.findByRole('button', { name: '上传文件' })
    await screen.findByText('此文件夹为空')
    await vi.waitFor(() => {
      expect(uploadButton.getAttribute('aria-disabled')).toBe('false')
      expect(fs.listDirectory).toHaveBeenCalledWith(undefined, expect.any(AbortSignal), SESSION)
    })
    const file = new File(['draft'], 'draft.txt', { type: 'text/plain' })
    const input = document.querySelector<HTMLInputElement>('input[data-workspace-upload]')
    expect(input).not.toBeNull()
    fireEvent.change(input as HTMLInputElement, { target: { files: [file] } })

    await vi.waitFor(() => {
      expect(uploadFile).toHaveBeenCalledWith(root.path, file)
    })
  })

  it('drops a previous workspace directory before listing a newly bound root', async () => {
    let root = '/workspace-a'
    const listDirectory = vi.fn(async (path?: string) => {
      const activePath = path ?? root
      const result = listing(activePath)
      result.home = root
      result.crumbs = [{ name: root.slice(1), path: root, hidden: false }]
      result.entries = []
      return result
    })
    const fs = {
      readFile: vi.fn(async () => {
        throw new Error('readFile must not be called')
      }),
      listDirectory,
    }
    const view = render(
      <WorkspaceFilePanel
        sessionId={SESSION}
        cwd="/workspace-a"
        initialDirectory="/workspace-a/docs"
        workspaces={fs}
        onOpenFile={noopOpenFile}
        t={t}
      />,
    )

    await vi.waitFor(() => {
      expect(listDirectory).toHaveBeenCalledWith('/workspace-a/docs', expect.any(AbortSignal), SESSION)
    })
    listDirectory.mockClear()
    root = '/workspace-b'
    view.rerender(
      <WorkspaceFilePanel
        sessionId={SESSION}
        cwd="/workspace-b"
        initialDirectory="/workspace-a/docs"
        workspaces={fs}
        onOpenFile={noopOpenFile}
        t={t}
      />,
    )

    await vi.waitFor(() => {
      expect(listDirectory).toHaveBeenCalledWith(undefined, expect.any(AbortSignal), SESSION)
    })
    expect(listDirectory.mock.calls.some(([path]) => typeof path === 'string' && path.startsWith('/workspace-a'))).toBe(
      false,
    )
  })

  it('asks the Host for the root when a retained panel moves to another session', async () => {
    const nextSession = 'next-preview-session' as SessionId
    const listDirectory = vi.fn(async (path?: string) => {
      const activePath = path ?? '/workspace'
      const result = listing(activePath)
      result.entries = []
      return result
    })
    const fs = {
      readFile: vi.fn(async () => {
        throw new Error('readFile must not be called')
      }),
      listDirectory,
    }
    const view = render(
      <WorkspaceFilePanel
        sessionId={SESSION}
        cwd="/workspace"
        initialDirectory="/workspace/docs"
        workspaces={fs}
        onOpenFile={noopOpenFile}
        t={t}
      />,
    )
    await vi.waitFor(() => {
      expect(listDirectory).toHaveBeenCalledWith('/workspace/docs', expect.any(AbortSignal), SESSION)
    })
    listDirectory.mockClear()

    view.rerender(
      <WorkspaceFilePanel sessionId={nextSession} cwd="/workspace" workspaces={fs} onOpenFile={noopOpenFile} t={t} />,
    )

    await vi.waitFor(() => {
      expect(listDirectory).toHaveBeenCalledWith(undefined, expect.any(AbortSignal), nextSession)
    })
    expect(listDirectory.mock.calls.some(([path]) => path === '/workspace/docs')).toBe(false)
  })

  it('rejects unsafe folder names locally and surfaces host creation failures', async () => {
    const directories = listing('/workspace')
    directories.entries = []
    const createDirectory = vi.fn(async () => {
      throw new Error('folder already exists')
    })
    const fs = workspaces(
      {
        path: '/workspace/readme.md',
        mediaType: 'text/plain',
        encoding: 'utf8',
        content: 'read me',
        size: 7,
      },
      directories,
      createDirectory,
    )
    render(
      <WorkspaceFilePanel
        sessionId={SESSION}
        cwd="/workspace"
        path="/workspace/readme.md"
        workspaces={fs}
        onOpenFile={noopOpenFile}
        t={t}
      />,
    )

    fireEvent.click(await screen.findByRole('button', { name: '新建文件夹' }))
    fireEvent.change(screen.getByPlaceholderText('文件夹名称'), { target: { value: '../escape' } })
    fireEvent.click(screen.getByRole('button', { name: '创建文件夹' }))
    expect(await screen.findByText('请输入不含路径分隔符的文件夹名称')).toBeTruthy()
    expect(createDirectory).not.toHaveBeenCalled()

    fireEvent.change(screen.getByPlaceholderText('文件夹名称'), { target: { value: 'reports' } })
    fireEvent.click(screen.getByRole('button', { name: '创建文件夹' }))
    expect(await screen.findByText('folder already exists')).toBeTruthy()
  })

  it('edits and saves UTF-8 workspace files through the injected executor path', async () => {
    const directories = listing('/workspace')
    directories.entries = [
      { name: 'readme.md', path: '/workspace/readme.md', hidden: false, kind: 'file', size: 9 },
    ]
    const fs = workspaces(
      {
        path: '/workspace/readme.md',
        mediaType: 'text/markdown',
        encoding: 'utf8',
        content: '# Before\n',
        size: 9,
      },
      directories,
    )
    const saveFile = vi.fn(async () => undefined)
    render(
      <WorkspaceFilePanel
        sessionId={SESSION}
        cwd="/workspace"
        path="/workspace/readme.md"
        workspaces={fs}
        saveFile={saveFile}
        onOpenFile={noopOpenFile}
        layout="workspace"
        t={t}
      />,
    )

    fireEvent.click(await screen.findByRole('button', { name: '编辑文件' }))
    const editor = screen.getByRole('textbox', { name: '编辑文件' })
    fireEvent.change(editor, { target: { value: '# After\n' } })
    expect(screen.getByText('未保存的修改')).toBeTruthy()
    fireEvent.keyDown(editor, { key: 's', ctrlKey: true })

    await vi.waitFor(() => {
      expect(saveFile).toHaveBeenCalledWith('/workspace/readme.md', '# After\n')
    })
    await vi.waitFor(() => {
      expect(screen.queryByRole('textbox', { name: '编辑文件' })).toBeNull()
    })
    expect(await screen.findByText('After')).toBeTruthy()
  })
})
