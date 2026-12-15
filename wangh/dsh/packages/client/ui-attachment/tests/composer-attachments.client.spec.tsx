// @vitest-environment jsdom

import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { act, cleanup, fireEvent, render } from '@testing-library/react'
import { createDocumentPortal } from '@deepseek-ai/dsh-client-ui-renderer/src/client/document-portal.tsx'
import type {
  ComposerAttachment, ComposerAttachmentsOwnerProps, ComposerAttachmentsProps,
} from '@deepseek-ai/dsh-client-ui-conversation/client'
import { pastedTextFile } from '@deepseek-ai/dsh-client-ui-primitives/client'
import { ComposerAttachments } from '../src/client/ComposerAttachments.tsx'

beforeEach(() => {
  vi.stubGlobal('ResizeObserver', class {
    observe(): void {}
    unobserve(): void {}
    disconnect(): void {}
  })
})

afterEach(() => {
  cleanup()
  vi.unstubAllGlobals()
})

const t = ((key: string, params?: Readonly<Record<string, unknown>>): string => {
  const messages: Record<string, string> = {
    'attachment.pending': '待发送附件',
    'attachment.scrollLeft': '向左滚动附件',
    'attachment.scrollRight': '向右滚动附件',
    'file.pending': '待发送文件',
    'file.uploading': '上传中…',
    'file.uploadFailed': '上传失败，点击重试',
    'file.label': '文件',
    'image.pending': '待发送图片',
    'image.original': '原图',
    'image.preview': '原图预览',
    'image.closePreview': '关闭原图预览',
    'image.openOriginal': '查看原图',
    'attachment.dropBlocked': '当前无法添加文件或图片',
    'attachment.dropTitle': '文件或图片拖动到此处即可添加',
  }
  if (key === 'file.remove') {
    const name = params?.name
    return `移除文件 ${typeof name === 'string' ? name : ''}`
  }
  if (key === 'file.retry') {
    const name = params?.name
    return `重试上传 ${typeof name === 'string' ? name : ''}`
  }
  if (key === 'image.remove') {
    const name = params?.name
    return `移除图片 ${typeof name === 'string' ? name : ''}`
  }
  if (key === 'attachment.dropDesc') {
    const count = params?.count
    const size = params?.size
    return `图片限制：最多 ${typeof count === 'number' ? String(count) : ''} 张，每张 ${typeof size === 'string' ? size : ''}`
  }
  return messages[key] ?? key
}) as ComposerAttachmentsProps['t']

function attachment(id: string, name = `${id}.png`): ComposerAttachment {
  return {
    kind: 'image',
    id: id as ComposerAttachment['id'],
    file: new File([Uint8Array.of(1)], name, { type: 'image/png' }),
    previewUrl: `blob:${id}`,
  }
}

function fileDraft(id: string, name = `${id}.pdf`): ComposerAttachment {
  return {
    kind: 'file',
    id: id as ComposerAttachment['id'],
    file: new File([Uint8Array.of(1, 2, 3)], name, { type: 'application/pdf' }),
  }
}

/** The renderer's portal into this test document, as a mounted Slot receives it. */
const Portal = createDocumentPortal(document)

function props(overrides: Partial<ComposerAttachmentsOwnerProps> = {}): Parameters<typeof ComposerAttachments>[0] {
  return {
    attachments: [],
    canAcceptDrop: true,
    onAddFiles: () => {},
    onRemoveAttachment: () => {},
    uploads: {},
    onRetryFile: () => {},
    uploadFailureText: (reason: string) => `refused:${reason}`,
    t,
    ...overrides,
    readFileDrag: () => undefined,
    useDocumentPortal: () => Portal,
  }
}

describe('ComposerAttachments', () => {
  it('keeps embedded conversation drops inside the conversation while the workspace owns its own files', () => {
    const onAddFiles = vi.fn()
    const view = render(<><div data-conversation-content><ComposerAttachments {...props({ onAddFiles })} /></div>
      <div data-testid="workspace"><div data-testid="folder">Folder</div></div></>)
    const conversation = view.container.querySelector('[data-conversation-content]')!
    const workspace = view.getByTestId('workspace')
    const folder = view.getByTestId('folder')
    const image = attachment('scoped').file
    const dataTransfer = { types: ['Files'], files: [image], items: [], dropEffect: 'none' }

    fireEvent.dragEnter(workspace, { dataTransfer })
    expect(view.queryByRole('status')).toBeNull()
    fireEvent.dragOver(folder, { dataTransfer })
    expect(view.queryByRole('status')).toBeNull()
    fireEvent.drop(folder, { dataTransfer })
    expect(onAddFiles).not.toHaveBeenCalled()

    fireEvent.dragEnter(conversation, { dataTransfer })
    expect(view.getByRole('status').parentElement).toBe(conversation)
    // Even a workspace handler stopping propagation must clear the composer hint.
    const stop = (event: Event) => { event.preventDefault(); event.stopPropagation() }
    workspace.addEventListener('dragover', stop)
    fireEvent.dragOver(workspace, { dataTransfer })
    expect(view.queryByRole('status')).toBeNull()
    workspace.removeEventListener('dragover', stop)
    fireEvent.dragOver(conversation, { dataTransfer })
    expect(view.getByRole('status')).toBeTruthy()
    fireEvent.drop(conversation, { dataTransfer })
    expect(onAddFiles).toHaveBeenCalledOnce()
    expect(onAddFiles).toHaveBeenCalledWith([image], new Set())
  })

  it('opens the picked file through the existing host preview without restoring or removing it', () => {
    const parent = { postMessage: vi.fn() }
    vi.stubGlobal('parent', parent)
    const file = fileDraft('preview', 'paste.txt')
    const onRemoveAttachment = vi.fn()
    const onPasteAsText = vi.fn()
    const view = render(<ComposerAttachments {...props({ attachments: [file], onRemoveAttachment, onPasteAsText })} />)
    fireEvent.click(view.getByText('paste.txt'))
    expect(parent.postMessage).toHaveBeenCalledWith({ type: 'wangh:dsh:file-preview', file: file.file }, window.location.origin)
    expect(onRemoveAttachment).not.toHaveBeenCalled()
    expect(onPasteAsText).not.toHaveBeenCalled()
  })

  it('accepts file drops anywhere on the document and keeps non-file drags native', () => {
    const onAddFiles = vi.fn()
    const view = render(<ComposerAttachments {...props({
      onAddFiles,
      dropLimits: { count: 20, size: '5MB' },
    })} />)

    expect(fireEvent.dragEnter(document.body, { dataTransfer: null })).toBe(true)
    const textTransfer = { types: ['text/plain'], files: [], dropEffect: 'none' }
    expect(fireEvent.dragEnter(document.body, { dataTransfer: textTransfer })).toBe(true)
    expect(fireEvent.dragOver(document.body, { dataTransfer: textTransfer })).toBe(true)
    expect(fireEvent.drop(document.body, { dataTransfer: textTransfer })).toBe(true)
    expect(view.queryByRole('status')).toBeNull()

    const image = attachment('dropped').file
    const dataTransfer = { types: ['Files'], files: [image], items: [], dropEffect: 'none' }
    expect(fireEvent.dragEnter(document.body, { dataTransfer })).toBe(false)
    expect(view.getByRole('status').textContent).toContain('文件或图片拖动到此处即可添加')
    expect(view.getByRole('status').textContent).toContain('图片限制：最多 20 张，每张 5MB')
    expect(fireEvent.dragOver(document.body, { dataTransfer })).toBe(false)
    expect(dataTransfer.dropEffect).toBe('copy')
    expect(fireEvent.drop(document.body, { dataTransfer })).toBe(false)
    expect(onAddFiles).toHaveBeenCalledWith([image], new Set())
    expect(view.queryByRole('status')).toBeNull()
  })

  it.each([true, false])('keeps modal file drops local when composer acceptance is %s', (canAcceptDrop) => {
    const onAddFiles = vi.fn()
    const onLocalDrop = vi.fn()
    const view = render(<>
      <ComposerAttachments {...props({ canAcceptDrop, onAddFiles })} />
      <div role="dialog" aria-modal="true" onDragOver={(event) => {
        event.preventDefault()
        event.dataTransfer.dropEffect = 'copy'
      }} onDrop={(event) => {
        event.preventDefault()
        onLocalDrop([...event.dataTransfer.files])
      }}><div data-testid="local-drop" /></div>
    </>)
    const image = attachment('modal').file
    const dataTransfer = { types: ['Files'], files: [image], items: [], dropEffect: 'none' }
    const target = view.getByTestId('local-drop')
    expect(fireEvent.dragEnter(target, { dataTransfer })).toBe(false)
    expect(view.queryByRole('status')).toBeNull()
    expect(fireEvent.dragOver(target, { dataTransfer })).toBe(false)
    expect(dataTransfer.dropEffect).toBe('copy')
    expect(fireEvent.drop(target, { dataTransfer })).toBe(false)
    expect(onLocalDrop).toHaveBeenCalledExactlyOnceWith([image])
    expect(onAddFiles).not.toHaveBeenCalled()
    expect(view.queryByRole('status')).toBeNull()
  })

  it.each(['inside', 'outside'])('rejects unclaimed file drags %s an open modal without browser navigation', (location) => {
    const onAddFiles = vi.fn()
    const view = render(<>
      <ComposerAttachments {...props({ onAddFiles })} />
      <div role="dialog" aria-modal="true" data-testid="modal" />
    </>)
    const dataTransfer = { types: ['Files'], files: [attachment('unclaimed').file], items: [], dropEffect: 'copy' }
    const target = location === 'inside' ? view.getByTestId('modal') : document.body
    expect(fireEvent.dragEnter(target, { dataTransfer })).toBe(false)
    expect(fireEvent.dragOver(target, { dataTransfer })).toBe(false)
    expect(dataTransfer.dropEffect).toBe('none')
    expect(fireEvent.drop(target, { dataTransfer })).toBe(false)
    expect(view.queryByRole('status')).toBeNull()
    expect(onAddFiles).not.toHaveBeenCalled()
  })

  it.each(['dragenter', 'dragover', 'dragleave', 'drop'])('resets an old file drag on modal %s and resumes after close', (type) => {
    const onAddFiles = vi.fn()
    const initial = props({ onAddFiles })
    const view = render(<><ComposerAttachments {...initial} /></>)
    const dataTransfer = { types: ['Files'], files: [attachment('resumed').file], items: [], dropEffect: 'copy' }
    fireEvent.dragEnter(document.body, { dataTransfer })
    fireEvent.dragEnter(document.body, { dataTransfer })
    expect(view.getByRole('status')).toBeTruthy()
    view.rerender(<><ComposerAttachments {...initial} /><div role="dialog" aria-modal="true" /></>)
    const event = new Event(type, { bubbles: true, cancelable: true })
    Object.defineProperty(event, 'dataTransfer', { value: dataTransfer })
    fireEvent(document.body, event)
    expect(view.queryByRole('status')).toBeNull()
    expect(onAddFiles).not.toHaveBeenCalled()
    view.rerender(<><ComposerAttachments {...initial} /></>)
    fireEvent.dragEnter(document.body, { dataTransfer })
    expect(view.getByRole('status')).toBeTruthy()
    fireEvent.dragLeave(document.body, { dataTransfer, clientX: 5, clientY: 5 })
    expect(view.queryByRole('status')).toBeNull()
    fireEvent.drop(document.body, { dataTransfer })
    expect(onAddFiles).toHaveBeenCalledExactlyOnceWith(dataTransfer.files, new Set())
  })

  it('keeps external drops available beside a nonmodal dialog', () => {
    const onAddFiles = vi.fn()
    const view = render(<>
      <ComposerAttachments {...props({ onAddFiles })} />
      <div role="dialog" aria-modal="false" />
    </>)
    const dataTransfer = { types: ['Files'], files: [attachment('nonmodal').file], items: [], dropEffect: 'none' }
    fireEvent.dragEnter(document.body, { dataTransfer })
    expect(view.getByRole('status')).toBeTruthy()
    fireEvent.dragOver(document.body, { dataTransfer })
    expect(dataTransfer.dropEffect).toBe('copy')
    fireEvent.drop(document.body, { dataTransfer })
    expect(onAddFiles).toHaveBeenCalledExactlyOnceWith(dataTransfer.files, new Set())
  })

  it('reports dropped directories from the entry API beside the dropped files', () => {
    const onAddFiles = vi.fn()
    render(<ComposerAttachments {...props({ onAddFiles })} />)
    const folder = new File([], 'project')
    const note = new File([Uint8Array.of(1)], 'notes.md', { type: 'text/markdown' })
    const entry = (isDirectory: boolean | null, file: File) => ({
      kind: 'file', getAsFile: () => new File([], file.name), webkitGetAsEntry: () => (isDirectory === null ? null : { isDirectory }),
    })
    fireEvent.drop(document.body, {
      dataTransfer: {
        types: ['Files'],
        files: [folder, note],
        items: [entry(true, folder), entry(false, note), { kind: 'string', getAsFile: () => null }],
        dropEffect: 'none',
      },
    })
    expect(onAddFiles).toHaveBeenCalledWith([folder, note], new Set([folder]))
    // An entry API that answers nothing, or a browser without it, reports no directories.
    fireEvent.drop(document.body, {
      dataTransfer: {
        types: ['Files'],
        files: [note],
        items: [entry(null, note), { kind: 'file', getAsFile: () => note }, entry(true, folder)],
        dropEffect: 'none',
      },
    })
    expect(onAddFiles).toHaveBeenLastCalledWith([note], new Set())
  })

  it('tracks nested file drags and clears an aborted drag', () => {
    const view = render(<ComposerAttachments {...props()} />)
    const dataTransfer = { types: ['Files'], files: [], items: [], dropEffect: 'none' }
    fireEvent.dragLeave(document.body, {
      dataTransfer: { types: ['text/plain'], files: [], dropEffect: 'none' },
    })
    fireEvent.dragEnter(document.body, { dataTransfer })
    fireEvent.dragEnter(document.body, { dataTransfer })
    fireEvent.dragLeave(document.body, { dataTransfer, relatedTarget: view.container, clientX: 5, clientY: 5 })
    expect(view.getByRole('status')).toBeTruthy()
    fireEvent.dragLeave(document.body, { dataTransfer, relatedTarget: view.container, clientX: 5, clientY: 5 })
    expect(view.queryByRole('status')).toBeNull()
    fireEvent.dragEnter(document.documentElement, { dataTransfer })
    const leftViewport = new Event('dragleave', { bubbles: true, cancelable: true })
    Object.defineProperties(leftViewport, {
      dataTransfer: { value: dataTransfer },
      clientX: { value: -1 },
      clientY: { value: 5 },
    })
    fireEvent(document.documentElement, leftViewport)
    expect(view.queryByRole('status')).toBeNull()
    fireEvent.dragEnter(document.body, { dataTransfer })
    fireEvent.dragEnd(window, { dataTransfer })
    expect(view.queryByRole('status')).toBeNull()
  })

  it('clears the overlay when another upload region consumes the drop', () => {
    const onAddFiles = vi.fn()
    const view = render(<ComposerAttachments {...props({ onAddFiles })} />)
    const dataTransfer = { types: ['Files'], files: [fileDraft('owned').file], items: [], dropEffect: 'none' }
    const region = document.createElement('div')
    document.body.append(region)
    const ownDrop = vi.fn((event: Event) => { event.preventDefault(); event.stopPropagation() })
    region.addEventListener('drop', ownDrop)
    fireEvent.dragEnter(view.container, { dataTransfer })
    fireEvent.dragEnter(region, { dataTransfer })
    expect(view.getByRole('status')).toBeTruthy()
    fireEvent.drop(region, { dataTransfer })
    expect(ownDrop).toHaveBeenCalledOnce()
    expect(view.queryByRole('status')).toBeNull()
    expect(onAddFiles).not.toHaveBeenCalled()
    region.remove()
  })

  it('clears an iframe exit even when dragleave no longer carries file types', () => {
    const onAddFiles = vi.fn()
    const view = render(<ComposerAttachments {...props({ onAddFiles })} />)
    const dataTransfer = { types: ['Files'], files: [], items: [], dropEffect: 'none' }
    fireEvent.dragEnter(view.container, { dataTransfer })
    fireEvent.dragEnter(view.container, { dataTransfer })
    const leftDocument = new Event('dragleave', { bubbles: true, cancelable: true })
    Object.defineProperties(leftDocument, {
      dataTransfer: { value: null },
      relatedTarget: { value: null },
      clientX: { value: window.innerWidth },
      clientY: { value: 5 },
    })
    fireEvent(view.container, leftDocument)
    expect(view.queryByRole('status')).toBeNull()
    expect(onAddFiles).not.toHaveBeenCalled()
  })

  it('clears cancelled drags on Escape, restored pointer input, focus loss, and document hiding', () => {
    const onAddFiles = vi.fn()
    const view = render(<ComposerAttachments {...props({ onAddFiles })} />)
    const dataTransfer = { types: ['Files'], files: [], items: [], dropEffect: 'none' }
    const enter = () => { fireEvent.dragEnter(view.container, { dataTransfer }); expect(view.getByRole('status')).toBeTruthy() }
    enter()
    fireEvent.keyDown(window, { key: 'Enter' })
    expect(view.getByRole('status')).toBeTruthy()
    fireEvent.keyDown(window, { key: 'Escape' })
    expect(view.queryByRole('status')).toBeNull()
    enter()
    fireEvent.pointerMove(window)
    expect(view.queryByRole('status')).toBeNull()
    enter()
    fireEvent.pointerDown(window)
    expect(view.queryByRole('status')).toBeNull()
    enter()
    fireEvent.blur(window)
    expect(view.queryByRole('status')).toBeNull()
    enter()
    const hidden = vi.spyOn(document, 'hidden', 'get').mockReturnValue(false)
    fireEvent(document, new Event('visibilitychange'))
    expect(view.getByRole('status')).toBeTruthy()
    hidden.mockReturnValue(true)
    fireEvent(document, new Event('visibilitychange'))
    expect(view.queryByRole('status')).toBeNull()
    hidden.mockRestore()
    expect(onAddFiles).not.toHaveBeenCalled()
  })

  it('shows a blocked drop without forwarding its files', () => {
    const onAddFiles = vi.fn()
    const view = render(<ComposerAttachments {...props({ canAcceptDrop: false, onAddFiles })} />)
    const image = attachment('blocked').file
    const dataTransfer = { types: ['Files'], files: [image], items: [], dropEffect: 'copy' }
    fireEvent.dragEnter(document.body, { dataTransfer })
    expect(view.getByRole('status').textContent).toBe('当前无法添加文件或图片')
    fireEvent.dragOver(document.body, { dataTransfer })
    expect(dataTransfer.dropEffect).toBe('none')
    fireEvent.drop(document.body, { dataTransfer })
    expect(onAddFiles).not.toHaveBeenCalled()
    expect(view.queryByRole('status')).toBeNull()
  })

  it('routes rail removal and closes previews on Escape or attachment removal', () => {
    const onRemoveAttachment = vi.fn()
    const image = attachment('draft-1', 'pixel.png')
    const initial = props({ attachments: [image], onRemoveAttachment })
    const view = render(<ComposerAttachments {...initial} />)

    fireEvent.click(view.getByRole('button', { name: '移除图片 pixel.png' }))
    expect(onRemoveAttachment).toHaveBeenCalledWith(image.id)
    fireEvent.click(view.getByTitle('查看原图'))
    expect(view.getByRole('dialog', { name: '原图预览' })).toBeTruthy()
    view.rerender(<ComposerAttachments {...props({ attachments: [], onRemoveAttachment })} />)
    expect(view.queryByRole('dialog', { name: '原图预览' })).toBeNull()

    view.rerender(<ComposerAttachments {...initial} />)
    fireEvent.click(view.getByTitle('查看原图'))
    fireEvent.keyDown(window, { key: 'Escape' })
    expect(view.queryByRole('dialog', { name: '原图预览' })).toBeNull()
  })

  it('keeps images and files in pick order inside one attachment rail', () => {
    const view = render(<ComposerAttachments {...props({
      attachments: [attachment('first'), fileDraft('middle'), attachment('last')],
      uploads: {
        middle: {
          status: 'ready', receiptId: 'receipt-middle' as never,
          file: { attachmentId: 'file-middle' as never, name: 'middle.pdf', bytes: 3 },
        },
      },
    })} />)
    const rail = view.getByRole('group', { name: '待发送附件' })
    expect([...rail.children].map((child) => {
      const image = child.querySelector('img')
      return image?.getAttribute('alt') ?? child.querySelector('[title]')?.getAttribute('title')
    })).toEqual(['first.png', 'middle.pdf', 'last.png'])
    expect(view.queryByRole('group', { name: '待发送文件' })).toBeNull()
  })

  it('labels an unnamed attachment and its original-image preview', () => {
    const image = attachment('unnamed', '')
    const view = render(<ComposerAttachments {...props({ attachments: [image] })} />)
    expect(view.getByAltText('待发送图片')).toBeTruthy()
    fireEvent.click(view.getByTitle('查看原图'))
    expect(view.getByAltText('原图')).toBeTruthy()
  })
})

describe('ComposerAttachments image uploads', () => {
  it('shows image upload progress, retries a failed image, and explains one the Host refused', () => {
    const onRetryFile = vi.fn()
    const view = render(<ComposerAttachments {...props({
      attachments: [
        attachment('measured'), attachment('streaming'), attachment('failed'), attachment('refused'), attachment('ready'),
      ],
      uploads: {
        measured: { status: 'uploading', loaded: 1, total: 2 },
        streaming: { status: 'uploading', loaded: 3 },
        failed: { status: 'error', message: 'boom' },
        refused: { status: 'error', message: 'too wide', reason: 'IMAGE_DIMENSION_TOO_LARGE' },
        ready: { status: 'ready', receiptId: 'receipt-ready' as never },
      },
      onRetryFile,
    })} />)
    expect(view.container.querySelector('[style="width: 50%;"]')).toBeTruthy()
    expect(view.getAllByTitle('查看原图').map(button => button.getAttribute('aria-busy')))
      .toEqual(['true', 'true', 'false'])
    fireEvent.click(view.getByRole('button', { name: '重试上传 failed.png' }))
    expect(onRetryFile).toHaveBeenCalledWith('failed')
    // A refusal names its reason and offers neither retry nor preview; removal stays available.
    fireEvent.click(view.getByRole('button', { name: 'refused:IMAGE_DIMENSION_TOO_LARGE' }))
    expect(onRetryFile).toHaveBeenCalledTimes(1)
    expect(view.queryByRole('button', { name: '重试上传 refused.png' })).toBeNull()
    expect(view.getByRole('button', { name: '移除图片 refused.png' })).toBeTruthy()
    expect(view.queryByRole('dialog', { name: '原图预览' })).toBeNull()
  })

  it('explains a failed image on hover and pins a refusal on tap', () => {
    vi.useFakeTimers()
    try {
      const view = render(<ComposerAttachments {...props({
        attachments: [attachment('failed'), attachment('refused')],
        uploads: {
          failed: { status: 'error', message: 'boom' },
          refused: { status: 'error', message: 'too wide', reason: 'IMAGE_DIMENSION_TOO_LARGE' },
        },
      })} />)
      // The stubbed ResizeObserver never measures, so the bubble mounts unplaced and hidden.
      const bubble = () => view.queryByRole('tooltip', { hidden: true })
      const retry = view.getByRole('button', { name: '重试上传 failed.png' })
      fireEvent.pointerEnter(retry)
      expect(bubble()).toBeNull()
      act(() => { vi.advanceTimersByTime(300) })
      expect(bubble()?.textContent).toBe('上传失败，点击重试')
      fireEvent.pointerLeave(retry)
      expect(bubble()).toBeNull()

      const refused = view.getByRole('button', { name: 'refused:IMAGE_DIMENSION_TOO_LARGE' })
      fireEvent.click(refused)
      expect(bubble()?.textContent).toBe('refused:IMAGE_DIMENSION_TOO_LARGE')
      expect(refused.getAttribute('aria-describedby')).toBe(bubble()?.id)
      fireEvent.pointerLeave(refused)
      expect(bubble()?.textContent).toBe('refused:IMAGE_DIMENSION_TOO_LARGE')
    } finally {
      vi.useRealTimers()
    }
  })

  it('names an image without a file name in its preview, retry, and remove controls', () => {
    const view = render(<ComposerAttachments {...props({
      attachments: [attachment('pasted', ''), attachment('shown', '')],
      uploads: { pasted: { status: 'error', message: 'boom' } },
    })} />)
    expect(view.getByRole('button', { name: '重试上传 待发送图片' })).toBeTruthy()
    expect(view.getAllByRole('button', { name: '移除图片 待发送图片' })).toHaveLength(2)
    expect(view.getByAltText('待发送图片')).toBeTruthy()
  })
})

describe('ComposerAttachments file drafts', () => {
  it('keeps one file card through upload and failure, then exposes pasted text restoration when ready', () => {
    const onPasteAsText = vi.fn()
    const file = { ...fileDraft('paste'), file: pastedTextFile('draft text', 'paste.txt') }
    const base = props({ attachments: [file], onPasteAsText })
    const view = render(<ComposerAttachments {...base} />)
    expect(view.getAllByTitle('paste.txt')).toHaveLength(1)
    expect(view.queryByRole('button', { name: 'file.pasteAsText' })).toBeNull()
    view.rerender(<ComposerAttachments {...base} uploads={{ paste: { status: 'error', message: 'failed' } }} />)
    expect(view.getAllByTitle('paste.txt')).toHaveLength(1)
    expect(view.getByRole('button', { name: '重试上传 paste.txt' })).toBeTruthy()
    expect(view.queryByRole('button', { name: 'file.pasteAsText' })).toBeNull()
    const uploads = { paste: { status: 'ready' as const, receiptId: 'receipt' as never,
      file: { attachmentId: 'file' as never, name: 'paste.txt', bytes: 10 } } }
    view.rerender(<ComposerAttachments {...base} uploads={uploads} />)
    expect(view.getAllByTitle('paste.txt')).toHaveLength(1)
    fireEvent.click(view.getByRole('button', { name: 'file.pasteAsText' }))
    expect(onPasteAsText).toHaveBeenCalledWith(file.id)
    view.rerender(<ComposerAttachments {...base} uploads={uploads} canAcceptDrop={false} />)
    expect(view.queryByRole('button', { name: 'file.pasteAsText' })).toBeNull()
  })

  it('renders uploading, ready, and failed cards with remove and retry affordances', () => {
    const onRemoveAttachment = vi.fn()
    const onRetryFile = vi.fn()
    const view = render(<ComposerAttachments {...props({
      attachments: [fileDraft('up'), fileDraft('ok'), fileDraft('bad')],
      uploads: {
        up: { status: 'uploading', loaded: 1, total: 4 },
        ok: {
          status: 'ready', receiptId: 'receipt-ok' as never,
          file: { attachmentId: 'file-ok' as never, name: 'ok.pdf', bytes: 3 },
        },
        bad: { status: 'error', message: 'boom' },
      },
      onRemoveAttachment,
      onRetryFile,
    })} />)
    const group = view.getByRole('group', { name: '待发送附件' })
    expect(group.textContent).toContain('上传中…')
    expect(view.getByRole('progressbar').getAttribute('aria-valuenow')).toBe('25')
    expect(group.textContent).toContain('ok.pdf')
    expect(group.textContent).toContain('PDF 3B')
    expect(group.textContent).toContain('上传失败，点击重试')
    fireEvent.click(view.getByRole('button', { name: '重试上传 bad.pdf' }))
    expect(onRetryFile).toHaveBeenCalledWith('bad')
    fireEvent.click(view.getByRole('button', { name: '移除文件 ok.pdf' }))
    expect(onRemoveAttachment).toHaveBeenCalledWith('ok')
  })

  it('treats a draft without upload state as uploading and keeps retry separate from remove', () => {
    const onRetryFile = vi.fn()
    const onRemoveAttachment = vi.fn()
    const view = render(<ComposerAttachments {...props({
      attachments: [fileDraft('pending'), fileDraft('bad')],
      uploads: { bad: { status: 'error', message: 'boom' } },
      onRetryFile,
      onRemoveAttachment,
    })} />)
    expect(view.getByRole('group', { name: '待发送附件' }).textContent).toContain('上传中…')
    const retry = view.getByRole('button', { name: '重试上传 bad.pdf' })
    const remove = view.getByRole('button', { name: '移除文件 bad.pdf' })
    expect(retry.contains(remove)).toBe(false)
    fireEvent.click(remove)
    expect(onRemoveAttachment).toHaveBeenCalledWith('bad')
    expect(onRetryFile).not.toHaveBeenCalled()
    fireEvent.click(retry)
    expect(onRetryFile).toHaveBeenCalledWith('bad')
  })

  it('uses the localized file label when the browser supplies no name', () => {
    const view = render(<ComposerAttachments {...props({
      attachments: [fileDraft('unnamed', '')],
      uploads: {
        unnamed: {
          status: 'ready', receiptId: 'receipt-unnamed' as never,
          file: { attachmentId: 'file-unnamed' as never, name: 'file', bytes: 3 },
        },
      },
    })} />)
    const group = view.getByRole('group', { name: '待发送附件' })
    expect(group.textContent).toContain('文件')
    expect(group.textContent).toContain('3B')
  })

  it('uses the shared leading-dot suffix in ready-file metadata', () => {
    const view = render(<ComposerAttachments {...props({
      attachments: [fileDraft('env', '.env')],
      uploads: {
        env: {
          status: 'ready', receiptId: 'receipt-env' as never,
          file: { attachmentId: 'file-env' as never, name: '.env', bytes: 3 },
        },
      },
    })} />)
    expect(view.getByTitle('.env').textContent).toContain('ENV 3B')
  })
})

it('accepts internal file tokens only inside the composer without the full-page overlay', () => {
  const file = new File([Uint8Array.of(1, 2)], 'original.pdf', { type: 'application/pdf' })
  const onAddFiles = vi.fn()
  const view = render(<div data-composer-card data-testid="composer"><ComposerAttachments {...props({ onAddFiles })}
    readFileDrag={transfer => transfer.getData('application/x-dsh-file') === 'token' ? file : undefined} /></div>)
  const data = new Map([['application/x-dsh-file', 'token']])
  const transfer = {
    types: ['application/x-dsh-file'], items: [], files: [],
    getData: (key: string) => data.get(key) ?? '',
  }
  fireEvent.dragEnter(document.body, { dataTransfer: transfer })
  fireEvent.dragOver(document.body, { dataTransfer: transfer })
  fireEvent.drop(document.body, { dataTransfer: transfer })
  expect(onAddFiles).not.toHaveBeenCalled()
  const target = view.getByTestId('composer')
  fireEvent.dragEnter(target, { dataTransfer: transfer })
  fireEvent.dragOver(target, { dataTransfer: transfer })
  expect(view.queryByText('文件或图片拖动到此处即可添加')).toBeNull()
  fireEvent.drop(target, { dataTransfer: transfer })
  expect(onAddFiles).toHaveBeenCalledExactlyOnceWith([file], new Set())
  data.set('application/x-dsh-file', 'foreign')
  fireEvent.drop(target, { dataTransfer: transfer })
  expect(onAddFiles).toHaveBeenCalledOnce()
})
