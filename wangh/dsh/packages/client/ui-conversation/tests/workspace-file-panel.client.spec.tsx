// @vitest-environment jsdom
/** Native DSH workspace preview acceptance: text, PDF, image, folders, and errors. */
import { afterEach, describe, expect, it, vi } from 'vitest'
import { act, cleanup, fireEvent, render, screen } from '@testing-library/react'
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
import { EditorView } from '@codemirror/view'

const originalParent = Object.getOwnPropertyDescriptor(window, 'parent')
const originalExitFullscreen = Object.getOwnPropertyDescriptor(document, 'exitFullscreen')
afterEach(() => {
  cleanup()
  if (originalParent === undefined) delete (window as unknown as { parent?: Window }).parent
  else Object.defineProperty(window, 'parent', originalParent)
  if (originalExitFullscreen === undefined) Reflect.deleteProperty(document, 'exitFullscreen')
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
    listDirectory: vi.fn(async (path?: string) => path === undefined || path === directories.path ? directories : listing(path)),
    ...(createDirectory === undefined ? {} : { createDirectory }),
  }
}

const noopOpenFile = () => undefined

async function editSource(text: string) {
  const content = await screen.findByRole('textbox', { name: '编辑文件' })
  const editor = EditorView.findFromDOM(content)!
  act(() => { editor.dispatch({ changes: { from: 0, to: editor.state.doc.length, insert: text } }) })
  return content
}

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
  it('keeps original-file downloads available when previewing fails', async () => {
    const fs = workspaces(new Error('Preview size limit'), {
      ...listing('/workspace'),
      entries: [{ name: 'large.zip', path: '/workspace/large.zip', kind: 'file', hidden: false, size: 30_000_000 }],
    })
    const downloadUrl = (path: string) => `/owned-chat/download?${new URLSearchParams({ path })}`
    render(<WorkspaceFilePanel
      sessionId={SESSION}
      cwd="/workspace"
      path="/workspace/large.zip"
      layout="workspace"
      workspaces={fs}
      downloadUrl={downloadUrl}
      onOpenFile={noopOpenFile}
      t={t}
    />)
    expect(await screen.findByText('Preview size limit')).toBeTruthy()
    const downloads = screen.getAllByRole('link', { name: '下载 large.zip' })
    expect(downloads).toHaveLength(2)
    for (const link of downloads) {
      expect(link.getAttribute('href')).toBe(downloadUrl('/workspace/large.zip'))
      expect(link.getAttribute('download')).toBe('large.zip')
    }
  })

  it('offers a current-folder delete action that uses recoverable trash and returns to the parent', async () => {
    const fs = workspaces({ path: '/workspace/src/a.txt', mediaType: 'text/plain', encoding: 'utf8', content: 'a', size: 1 })
    const changeEntry = vi.fn(async () => undefined)
    render(<WorkspaceFilePanel
      sessionId={SESSION} cwd="/workspace" workspaces={fs} changeEntry={changeEntry}
      onOpenFile={noopOpenFile} layout="workspace" t={t}
    />)
    await screen.findByRole('button', { name: 'src, 文件夹' })
    expect(screen.queryByRole('button', { name: '删除当前文件夹' })).toBeNull()
    fireEvent.click(screen.getByRole('button', { name: 'src, 文件夹' }))
    fireEvent.click(await screen.findByRole('button', { name: '删除当前文件夹' }))
    expect(screen.getByText('将 src 移到回收区？')).toBeTruthy()
    fireEvent.submit(screen.getByText('将 src 移到回收区？').closest('form')!)
    await act(async () => undefined)
    expect(changeEntry).toHaveBeenCalledWith('/workspace/src', 'trash', 'src')
    expect(screen.queryByRole('button', { name: '删除当前文件夹' })).toBeNull()
  })

  it('does not open a renamed entry after the owning session changes', async () => {
    const pending = Promise.withResolvers<undefined>()
    const changeEntry = vi.fn(() => pending.promise)
    const onOpenFile = vi.fn()
    const fs = workspaces({ path: '/workspace/src/a.txt', mediaType: 'text/plain', encoding: 'utf8', content: 'a', size: 1 })
    const props = { sessionId: SESSION, cwd: '/workspace', path: '/workspace/src/a.txt', workspaces: fs, onOpenFile, changeEntry, layout: 'workspace' as const, t }
    const panel = render(<WorkspaceFilePanel {...props} />)
    fireEvent.click((await screen.findAllByRole('button', { name: '重命名 src' }))[0]!)
    fireEvent.change(screen.getByRole('textbox', { name: '重命名' }), { target: { value: 'source' } })
    fireEvent.click(screen.getByRole('button', { name: '确认' }))
    expect(changeEntry).toHaveBeenCalledWith('/workspace/src', 'rename', 'source')

    panel.rerender(<WorkspaceFilePanel {...props} sessionId={'next-session' as SessionId} />)
    await act(async () => { pending.resolve(undefined) })
    expect(onOpenFile).not.toHaveBeenCalled()
    expect(screen.queryByRole('textbox', { name: '重命名' })).toBeNull()
  })

  it('recycles the selected file only after confirmation and closes its preview', async () => {
    const entries = listing('/workspace')
    entries.entries = [{ name: 'a.txt', path: '/workspace/a.txt', hidden: false, kind: 'file' }]
    const fs = workspaces({ path: '/workspace/a.txt', mediaType: 'text/plain', encoding: 'utf8', content: 'a', size: 1 }, entries)
    const changeEntry = vi.fn(async () => { entries.entries = [] })
    const onCloseFile = vi.fn()
    render(<WorkspaceFilePanel sessionId={SESSION} cwd="/workspace" path="/workspace/a.txt" workspaces={fs} onOpenFile={noopOpenFile} onCloseFile={onCloseFile} changeEntry={changeEntry} layout="workspace" t={t} />)
    fireEvent.click(await screen.findByRole('button', { name: '删除 a.txt' }))
    expect(changeEntry).not.toHaveBeenCalled()
    fireEvent.click(screen.getByRole('button', { name: '确认' }))
    await vi.waitFor(() => { expect(onCloseFile).toHaveBeenCalledOnce() })
    expect(changeEntry).toHaveBeenCalledWith('/workspace/a.txt', 'trash', 'a.txt')
  })

  it('keeps the current preview when an earlier file save completes', async () => {
    const pending = Promise.withResolvers<undefined>()
    const fs = workspaces({ path: '/workspace/a.md', mediaType: 'text/markdown', encoding: 'utf8', content: '# Before', size: 8 })
    const saveFile = vi.fn(() => pending.promise)
    const props = { sessionId: SESSION, cwd: '/workspace', workspaces: fs, saveFile, onOpenFile: noopOpenFile, t }
    const panel = render(<WorkspaceFilePanel {...props} path="/workspace/a.md" />)
    fireEvent.click(await screen.findByRole('tab', { name: '源代码' }))
    const editor = await editSource('# Saved A')
    fireEvent.keyDown(editor, { key: 's', ctrlKey: true })

    fs.readFile.mockResolvedValue({ path: '/workspace/b.md', mediaType: 'text/markdown', encoding: 'utf8', content: '# Current B', size: 11 })
    panel.rerender(<WorkspaceFilePanel {...props} path="/workspace/b.md" />)
    await screen.findByRole('heading', { name: 'Current B' })
    await act(async () => { pending.resolve(undefined) })
    expect(screen.getByRole('heading', { name: 'Current B' })).toBeTruthy()
    expect(screen.queryByRole('heading', { name: 'Saved A' })).toBeNull()
  })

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
          images: [],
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
      images: [],
    }
    expect(
      docxPreviewResult(
        { origin: request.origin, source: parent, data: response },
        request.address,
        parent,
        request.origin,
      ),
    ).toEqual({ ...request.address, ok: true, html: '<p>Ready</p>', images: [] })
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
      expect(fs.listDirectory).toHaveBeenCalledWith(undefined, expect.any(AbortSignal), SESSION)
      expect(fs.readFile).toHaveBeenCalledWith(SESSION, '/workspace/main.ts', expect.any(AbortSignal))
      expect(screen.getByRole('textbox', { name: '编辑文件' }).textContent).toContain('export {}')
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

  it('renders UTF-8 source in the wrapped editor and loads parent folders', async () => {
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
      expect(screen.getByRole('textbox', { name: '编辑文件' }).textContent).toContain('const answer = 42')
    })
    expect(screen.getByTitle('/src/main.ts')).toBeTruthy()
    expect(screen.getByText('main.ts')).toBeTruthy()
    expect(screen.getAllByText('src').length).toBeGreaterThan(0)
    expect(fs.readFile).toHaveBeenCalledWith(SESSION, '/workspace/src/main.ts', expect.any(AbortSignal))
    expect(fs.listDirectory).toHaveBeenCalledWith('/workspace/src', expect.any(AbortSignal), SESSION)
  })

  it('opens a Markdown outline and quotes selected text into the current draft', async () => {
    const fs = workspaces({
      path: '/workspace/README.md',
      mediaType: 'text/markdown',
      encoding: 'utf8',
      content: '# Release notes\n\n**Ready**',
      size: 27,
    })
    const onReference = vi.fn(() => true)
    render(
      <WorkspaceFilePanel
        sessionId={SESSION}
        cwd="/workspace"
        path="/workspace/README.md"
        workspaces={fs}
        onReference={onReference}
        onOpenFile={noopOpenFile}
        t={t}
      />,
    )

    const heading = await screen.findByRole('heading', { name: 'Release notes' })
    heading.scrollIntoView = vi.fn()
    expect(screen.getByText('Ready').tagName).toBe('STRONG')
    expect(document.querySelector('[data-preview-kind="markdown"]')).not.toBeNull()
    expect(document.querySelector('[data-markdown-preview]')).not.toBeNull()
    expect(screen.queryByRole('menu')).toBeNull()
    fireEvent.click(screen.getByRole('button', { name: '文档大纲' }))
    fireEvent.click(screen.getByRole('menuitem', { name: 'Release notes' }))
    expect(heading.scrollIntoView).toHaveBeenCalledWith({ block: 'start', behavior: 'auto' })
    expect(screen.queryByRole('menu')).toBeNull()

    const quote = screen.getByRole('button', { name: '引用选中文字' }) as HTMLButtonElement
    expect(quote.disabled).toBe(true)
    const text = screen.getByText('Ready')
    const selectText = () => {
      const range = document.createRange()
      range.selectNodeContents(text)
      window.getSelection()!.removeAllRanges()
      window.getSelection()!.addRange(range)
      fireEvent.pointerUp(text)
    }
    selectText()
    expect(quote.disabled).toBe(false)
    fireEvent.pointerDown(document.body)
    expect(quote.disabled).toBe(true)
    selectText()
    fireEvent.click(quote)
    expect(onReference).toHaveBeenCalledExactlyOnceWith('/workspace/README.md', 'Ready')
    expect(quote.disabled).toBe(true)
  })

  it('loads file changes only when opened and uses the existing details target', async () => {
    const change = { path: '/workspace/src/main.ts', time: 1, target: { turnSeq: 1, callId: 'write' } }
    const listChanges = vi.fn(() => [change])
    const onOpenChange = vi.fn()
    render(<WorkspaceFilePanel
      sessionId={SESSION} cwd="/workspace" layout="workspace"
      workspaces={workspaces({ path: '/workspace/src/main.ts', mediaType: 'text/plain', encoding: 'utf8', content: 'content', size: 7 })}
      listChanges={listChanges} onOpenChange={onOpenChange} onOpenFile={noopOpenFile} t={t}
    />)
    await screen.findByRole('button', { name: 'src, 文件夹' })
    expect(listChanges).not.toHaveBeenCalled()
    fireEvent.click(screen.getByRole('button', { name: '文件改动' }))
    fireEvent.click(screen.getByRole('button', { name: 'main.ts' }))
    fireEvent.click(screen.getByRole('button', { name: '查看操作' }))
    expect(listChanges).toHaveBeenCalledOnce()
    expect(onOpenChange).toHaveBeenCalledExactlyOnceWith(change)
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
    const frame = document.querySelector<HTMLIFrameElement>('[data-workspace-text-editor] iframe')!
    expect(frame.getAttribute('sandbox')).toBe('allow-scripts allow-downloads')
    expect(frame.srcdoc).toBe(source)
    fireEvent.click(screen.getByRole('tab', { name: '源代码' }))
    expect((await screen.findByRole('textbox', { name: '编辑文件' })).textContent).toContain('Workspace report')
  })

  it('places the file tree before the viewer with one internal divider', async () => {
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
    expect(screen.getAllByRole('separator')).toHaveLength(1)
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
      expect(screen.getByRole('textbox', { name: '编辑文件' }).textContent).toContain('const answer = 42')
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
    fireEvent.click(screen.getByLabelText('关闭文件预览'))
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

  it.each(['details', 'workspace'] as const)('uploads browser files and displays them in the selected %s folder', async (layout) => {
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
    const uploadFile = vi.fn(async () => {
      reports.entries = [{ name: 'report.txt', path: '/workspace/reports/report.txt', hidden: false, kind: 'file' }]
      return 'reports/report.txt'
    })
    const onOpenFile = vi.fn()
    render(
      <WorkspaceFilePanel
        sessionId={SESSION}
        cwd="/workspace"
        workspaces={fs}
        uploadFile={uploadFile}
        onOpenFile={onOpenFile}
        layout={layout}
        t={t}
      />,
    )

    fireEvent.click(await screen.findByRole('button', { name: /reports/ }))
    await vi.waitFor(() => {
      expect(fs.listDirectory).toHaveBeenCalledWith('/workspace/reports', expect.any(AbortSignal), SESSION)
    })

    const file = new File(['quarterly'], 'report.txt', { type: 'text/plain' })
    const uploadButton = screen.getByRole('button', { name: '上传附件' }) as HTMLButtonElement
    await vi.waitFor(() => {
      expect(uploadButton.disabled).toBe(false)
    })
    const input = document.querySelector<HTMLInputElement>('input[data-workspace-upload]')!
    const openPicker = vi.spyOn(input, 'click')
    fireEvent.click(uploadButton)
    fireEvent.click(await screen.findByRole('menuitem', { name: '上传文件' }))
    expect(openPicker).toHaveBeenCalledOnce()
    expect(screen.queryByRole('menu')).toBeNull()
    fireEvent.change(input, { target: { files: [file] } })

    await vi.waitFor(() => {
      expect(uploadFile).toHaveBeenCalledWith('/workspace/reports', file, expect.any(AbortSignal), expect.any(Function))
      expect(fs.listDirectory.mock.calls.filter(([path]) => path === '/workspace/reports')).toHaveLength(2)
    })
    fireEvent.click(await screen.findByRole('button', { name: 'report.txt' }))
    expect(onOpenFile).toHaveBeenCalledWith('/workspace/reports/report.txt')
  })

  it.each(['root', 'selected'] as const)('keeps tree rows and focus while upload refreshes settle %s first', async (first) => {
    const root = listing('/workspace')
    root.entries = [{ name: 'reports', path: '/workspace/reports', hidden: false, kind: 'directory' }]
    const reports = listing('/workspace/reports')
    reports.entries = [{ name: 'existing.txt', path: '/workspace/reports/existing.txt', hidden: false, kind: 'file' }]
    const refreshedReports: DirectoryListing = {
      ...reports,
      entries: [...reports.entries, { name: 'notes.txt', path: '/workspace/reports/notes.txt', hidden: false, kind: 'file' }],
    }
    const rootRefresh = Promise.withResolvers<DirectoryListing>()
    const selectedRefresh = Promise.withResolvers<DirectoryListing>()
    let uploaded = false
    const fs = {
      readFile: vi.fn(async () => { throw new Error('No preview was requested') }),
      listDirectory: vi.fn((path?: string) => {
        if (uploaded) return path === reports.path ? selectedRefresh.promise : rootRefresh.promise
        return Promise.resolve(path === reports.path ? reports : root)
      }),
    }
    const uploadFile = vi.fn(async () => {
      uploaded = true
      return 'reports/notes.txt'
    })
    const onOpenFile = vi.fn()
    render(<WorkspaceFilePanel
      sessionId={SESSION} cwd="/workspace" initialDirectory={reports.path} layout="workspace"
      workspaces={fs} uploadFile={uploadFile} onOpenFile={onOpenFile} t={t}
    />)

    const existing = await screen.findByRole('button', { name: 'existing.txt' })
    existing.focus()
    const file = new File(['workspace upload'], 'notes.txt', { type: 'text/plain' })
    fireEvent.drop(screen.getByLabelText('文件预览'), { dataTransfer: { types: ['Files'], files: [file] } })

    await screen.findByText(t('file.loadingFolder'))
    expect(uploadFile).toHaveBeenCalledWith(reports.path, file, expect.any(AbortSignal), expect.any(Function))
    expect(screen.getByRole('button', { name: 'reports, 文件夹' })).toBeTruthy()
    expect(screen.getByRole('button', { name: 'existing.txt' })).toBe(existing)
    expect(document.activeElement).toBe(existing)

    await act(async () => {
      if (first === 'root') rootRefresh.resolve(root)
      else selectedRefresh.resolve(refreshedReports)
    })
    expect(screen.getByText(t('file.loadingFolder'))).toBeTruthy()
    expect(screen.queryByRole('button', { name: 'notes.txt' })).toBeNull()
    expect(screen.getByRole('button', { name: 'existing.txt' })).toBe(existing)
    expect(document.activeElement).toBe(existing)

    await act(async () => {
      if (first === 'root') selectedRefresh.resolve(refreshedReports)
      else rootRefresh.resolve(root)
    })
    expect(screen.queryByText(t('file.loadingFolder'))).toBeNull()
    expect(screen.getByRole('button', { name: 'existing.txt' })).toBe(existing)
    expect(document.activeElement).toBe(existing)
    fireEvent.click(screen.getByRole('button', { name: 'notes.txt' }))
    expect(onOpenFile).toHaveBeenCalledWith('/workspace/reports/notes.txt')
  })

  it.each(['session', 'workspace'] as const)('clears retained rows when the %s changes during a refresh', async (change) => {
    const original = listing('/workspace')
    original.entries = [{ name: 'original.txt', path: '/workspace/original.txt', hidden: false, kind: 'file' }]
    const nextRoot = change === 'workspace' ? '/next-workspace' : '/workspace'
    const next: DirectoryListing = {
      ...listing(nextRoot),
      home: nextRoot,
      crumbs: [{ name: 'next', path: nextRoot, hidden: false }],
      entries: [{ name: 'current.txt', path: `${nextRoot}/current.txt`, hidden: false, kind: 'file' }],
    }
    const oldRefresh = Promise.withResolvers<DirectoryListing>()
    const nextListing = Promise.withResolvers<DirectoryListing>()
    const fs = {
      readFile: vi.fn(async () => { throw new Error('No preview was requested') }),
      listDirectory: vi.fn<(
        path?: string, signal?: AbortSignal, sessionId?: SessionId,
      ) => Promise<DirectoryListing>>()
        .mockResolvedValueOnce(original)
        .mockReturnValueOnce(oldRefresh.promise)
        .mockReturnValue(nextListing.promise),
    }
    const props = { sessionId: SESSION, cwd: '/workspace', workspaces: fs, onOpenFile: noopOpenFile, layout: 'workspace' as const, t }
    const view = render(<WorkspaceFilePanel {...props} />)
    await screen.findByRole('button', { name: 'original.txt' })
    fireEvent.click(screen.getByRole('button', { name: '刷新文件夹' }))
    await screen.findByText(t('file.loadingFolder'))
    expect(screen.getByRole('button', { name: 'original.txt' })).toBeTruthy()
    const previousSignal = fs.listDirectory.mock.calls[1]?.[1]

    view.rerender(<WorkspaceFilePanel
      {...props} cwd={nextRoot} sessionId={change === 'session' ? 'next-preview-session' as SessionId : SESSION}
    />)
    expect(screen.queryByRole('button', { name: 'original.txt' })).toBeNull()
    expect(previousSignal?.aborted).toBe(true)
    await act(async () => { oldRefresh.resolve(original) })
    expect(screen.queryByRole('button', { name: 'original.txt' })).toBeNull()
    await act(async () => { nextListing.resolve(next) })
    expect(screen.getByRole('button', { name: 'current.txt' })).toBeTruthy()
    expect(screen.queryByRole('button', { name: 'original.txt' })).toBeNull()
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
    const outsideDrop = vi.fn()
    const outsideDrag = vi.fn()
    render(
      <div onDrop={outsideDrop} onDragOver={outsideDrag}>
      <WorkspaceFilePanel
        sessionId={SESSION}
        cwd="/workspace"
        workspaces={fs}
        uploadFile={uploadFile}
        onOpenFile={noopOpenFile}
        t={t}
      />
      </div>,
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
      expect(uploadFile).toHaveBeenCalledWith('/workspace', file, expect.any(AbortSignal), expect.any(Function))
      expect(fs.listDirectory).toHaveBeenCalledTimes(2)
    })
    expect(screen.queryByText('上传到当前文件夹')).toBeNull()
    expect(uploadFile).toHaveBeenCalledOnce()
    expect(outsideDrop).not.toHaveBeenCalled()
    expect(outsideDrag).not.toHaveBeenCalled()
  })

  it('claims workspace drops while uploading is unavailable', async () => {
    const outsideDrop = vi.fn()
    const outsideDrag = vi.fn()
    render(<div onDrop={outsideDrop} onDragOver={outsideDrag}>
      <WorkspaceFilePanel sessionId={SESSION} cwd="/workspace"
        workspaces={{ listDirectory: vi.fn(async () => listing('/workspace')), readFile: vi.fn() }}
        onOpenFile={noopOpenFile} t={t} />
    </div>)
    const viewer = await screen.findByLabelText('文件预览')
    const transfer = { types: ['Files'], files: [new File(['file'], 'notes.txt')], dropEffect: 'copy' }
    expect(fireEvent.dragOver(viewer, { dataTransfer: transfer })).toBe(false)
    expect(transfer.dropEffect).toBe('none')
    expect(fireEvent.drop(viewer, { dataTransfer: transfer })).toBe(false)
    expect(outsideDrag).not.toHaveBeenCalled()
    expect(outsideDrop).not.toHaveBeenCalled()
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

    const uploadButton = await screen.findByRole('button', { name: '上传附件' }) as HTMLButtonElement
    await screen.findByText('此文件夹为空')
    await vi.waitFor(() => {
      expect(uploadButton.disabled).toBe(false)
      expect(fs.listDirectory).toHaveBeenCalledWith(undefined, expect.any(AbortSignal), SESSION)
    })
    const file = new File(['draft'], 'draft.txt', { type: 'text/plain' })
    const input = document.querySelector<HTMLInputElement>('input[data-workspace-upload]')
    expect(input).not.toBeNull()
    fireEvent.change(input as HTMLInputElement, { target: { files: [file] } })

    await vi.waitFor(() => {
      expect(uploadFile).toHaveBeenCalledWith(root.path, file, expect.any(AbortSignal), expect.any(Function))
    })
  })

  it('opens the folder picker from attachments and preserves nested paths', async () => {
    const fs = {
      listDirectory: vi.fn(async () => listing('/workspace')),
      readFile: vi.fn(),
    }
    const uploadFile = vi.fn(async () => 'project/docs/report.txt')
    render(<WorkspaceFilePanel sessionId={SESSION} cwd="/workspace" workspaces={fs}
      uploadFile={uploadFile} onOpenFile={noopOpenFile} t={t} />)
    const button = await screen.findByRole('button', { name: '上传附件' }) as HTMLButtonElement
    await vi.waitFor(() => { expect(button.disabled).toBe(false) })
    const input = document.querySelector<HTMLInputElement>('input[webkitdirectory]')!
    const openPicker = vi.spyOn(input, 'click')
    fireEvent.click(button)
    fireEvent.click(await screen.findByRole('menuitem', { name: '上传文件夹' }))
    expect(openPicker).toHaveBeenCalledOnce()
    expect(screen.queryByRole('menu')).toBeNull()

    const file = new File(['report'], 'report.txt', { type: 'text/plain' })
    Object.defineProperty(file, 'webkitRelativePath', { value: 'project/docs/report.txt' })
    fireEvent.change(input, { target: { files: [file] } })
    await vi.waitFor(() => {
      expect(uploadFile).toHaveBeenCalledWith('/workspace/project/docs', file, expect.any(AbortSignal), expect.any(Function))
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
    const saveFile = vi.fn(async (path: string, content: string) => {
      fs.readFile.mockResolvedValue({ path, content, mediaType: 'text/markdown', encoding: 'utf8', size: content.length })
    })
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

    fireEvent.click(await screen.findByRole('tab', { name: '源代码' }))
    const editor = await editSource('# After\n')
    expect(screen.getByText('未保存的修改')).toBeTruthy()
    fireEvent.keyDown(editor, { key: 's', ctrlKey: true })

    await vi.waitFor(() => {
      expect(saveFile).toHaveBeenCalledWith('/workspace/readme.md', '# After\n', '# Before\n')
    })
    expect(await screen.findByText('已保存')).toBeTruthy()
    expect(screen.getByRole('textbox', { name: '编辑文件' })).toBeTruthy()
    fireEvent.click(screen.getByRole('tab', { name: '预览' }))
    expect(await screen.findByRole('heading', { name: 'After' })).toBeTruthy()
  })

  it('cancels edits back to the last saved file without writing to the executor', async () => {
    const fs = workspaces({ path: '/workspace/note.txt', mediaType: 'text/plain', encoding: 'utf8', content: 'Original', size: 8 })
    const saveFile = vi.fn(async (path: string, content: string) => {
      fs.readFile.mockResolvedValue({ path, content, mediaType: 'text/plain', encoding: 'utf8', size: content.length })
    })
    render(<WorkspaceFilePanel sessionId={SESSION} cwd="/workspace" path="/workspace/note.txt"
      workspaces={fs} saveFile={saveFile} onOpenFile={noopOpenFile} t={t} />)
    const editor = await editSource('Discard this')
    fireEvent.click(screen.getByRole('button', { name: t('file.cancelEdit') }))
    expect(editor.textContent).toBe('Original')
    expect(saveFile).not.toHaveBeenCalled()
    expect((screen.getByRole('button', { name: t('file.save') }) as HTMLButtonElement).disabled).toBe(true)
    await editSource('Saved version')
    fireEvent.click(screen.getByRole('button', { name: t('file.save') }))
    await screen.findByText(t('file.saved'))
    await editSource('Discard later changes')
    fireEvent.click(screen.getByRole('button', { name: t('file.cancelEdit') }))
    expect(editor.textContent).toBe('Saved version')
    expect(saveFile).toHaveBeenCalledTimes(1)
  })

  it('keeps failed saves editable and allows cancellation after the request settles', async () => {
    const pending = Promise.withResolvers<void>()
    const fs = workspaces({ path: '/workspace/note.txt', mediaType: 'text/plain', encoding: 'utf8', content: 'Original', size: 8 })
    const saveFile = vi.fn(() => pending.promise)
    render(<WorkspaceFilePanel sessionId={SESSION} cwd="/workspace" path="/workspace/note.txt"
      workspaces={fs} saveFile={saveFile} onOpenFile={noopOpenFile} t={t} />)
    const editor = await editSource('Still editable')
    fireEvent.click(screen.getByRole('button', { name: t('file.save') }))
    expect((screen.getByRole('button', { name: t('file.cancelEdit') }) as HTMLButtonElement).disabled).toBe(true)
    await act(async () => { pending.reject(new Error('Write failed')) })
    expect(await screen.findByRole('alert')).toBeTruthy()
    expect(editor.textContent).toBe('Still editable')
    fireEvent.click(screen.getByRole('button', { name: t('file.cancelEdit') }))
    expect(editor.textContent).toBe('Original')
    expect(screen.queryByRole('alert')).toBeNull()
    expect(saveFile).toHaveBeenCalledTimes(1)
  })

  it('reuses an opened file until the workspace changes and preserves current edits on refresh', async () => {
    const fs = {
      listDirectory: vi.fn(async () => listing('/workspace')),
      readFile: vi.fn(async (_session: SessionId, path: string) => ({
        path, mediaType: 'text/plain', encoding: 'utf8' as const, content: path.endsWith('a.txt') ? 'A' : 'B', size: 1,
      })),
    }
    const props = { sessionId: SESSION, cwd: '/workspace', workspaces: fs, onOpenFile: noopOpenFile, saveFile: vi.fn(async () => undefined), t }
    const panel = render(<WorkspaceFilePanel {...props} path="/workspace/a.txt" />)
    expect((await screen.findByRole('textbox', { name: '编辑文件' })).textContent).toBe('A')
    panel.rerender(<WorkspaceFilePanel {...props} path="/workspace/b.txt" />)
    await vi.waitFor(() => { expect(screen.getByRole('textbox', { name: '编辑文件' }).textContent).toBe('B') })
    const reads = fs.readFile.mock.calls.length
    panel.rerender(<WorkspaceFilePanel {...props} path="/workspace/a.txt" />)
    await vi.waitFor(() => { expect(screen.getByRole('textbox', { name: '编辑文件' }).textContent).toBe('A') })
    expect(fs.readFile).toHaveBeenCalledTimes(reads)
    const editor = await editSource('Unsaved A')
    panel.rerender(<WorkspaceFilePanel {...props} path="/workspace/a.txt" changeVersion={1} />)
    await vi.waitFor(() => { expect(fs.readFile).toHaveBeenCalledTimes(reads + 1) })
    expect(screen.getByRole('textbox', { name: '编辑文件' })).toBe(editor)
    expect(editor.textContent).toBe('Unsaved A')
    expect(screen.getByRole('button', { name: t('code.wrap') }).getAttribute('aria-pressed')).toBe('true')
    fireEvent.click(screen.getByRole('button', { name: t('code.wrap') }))
    expect(editor.classList.contains('cm-lineWrapping')).toBe(false)
  })
})
