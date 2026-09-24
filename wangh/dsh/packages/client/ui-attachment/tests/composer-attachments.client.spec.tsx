// @vitest-environment jsdom

import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { act, cleanup, fireEvent, render } from '@testing-library/react'
import type {
  ComposerAttachment, ComposerAttachmentsOwnerProps, ComposerAttachmentsProps,
} from '@deepseek-ai/dsh-client-ui-conversation/client'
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
    'image.pending': '待发送图片',
    'image.original': '原图',
    'image.preview': '原图预览',
    'image.closePreview': '关闭原图预览',
    'image.openOriginal': '查看原图',
    'image.scrollLeft': '向左滚动图片',
    'image.scrollRight': '向右滚动图片',
    'file.dropBlocked': '当前无法上传文件',
    'file.dropTitle': '拖动文件到此处上传',
    'file.pendingAttachments': '待发送附件',
    'file.unknownType': '文件',
  }
  if (key === 'image.remove') {
    const name = params?.name
    return `移除图片 ${typeof name === 'string' ? name : ''}`
  }
  if (key === 'file.openNamed' || key === 'file.removeAttachment') {
    return `${key === 'file.openNamed' ? '预览' : '移除'} ${String(params?.name)}`
  }
  if (key === 'file.dropDesc') {
    const count = params?.count
    const size = params?.size
    return `最多 ${typeof count === 'number' ? String(count) : ''} 张，每张 ${typeof size === 'string' ? size : ''}`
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

function props(overrides: Partial<ComposerAttachmentsOwnerProps> = {}): ComposerAttachmentsProps {
  return {
    attachments: [],
    files: [],
    uploads: [],
    canAcceptDrop: true,
    onAddFiles: () => {},
    onRemoveImage: () => {},
    onOpenFile: () => {},
    onRemoveFile: () => {},
    onRetryUpload: () => {},
    onRemoveUpload: () => {},
    locked: false,
    t,
    ...overrides,
  } as unknown as ComposerAttachmentsProps
}

describe('ComposerAttachments', () => {
  it('releases an external drag when the frame stops receiving drag events', () => {
    vi.useFakeTimers()
    try {
      const onAddFiles = vi.fn()
      const view = render(<div data-conversation-drop-target=""><ComposerAttachments {...props({ onAddFiles })} /></div>)
      const target = view.container.firstElementChild!
      const dataTransfer = { types: ['Files'], files: [], dropEffect: 'none' }
      fireEvent.dragEnter(target, { dataTransfer })
      act(() => { vi.advanceTimersByTime(800) })
      fireEvent.dragOver(target, { dataTransfer })
      act(() => { vi.advanceTimersByTime(800) })
      expect(view.queryByRole('status')).not.toBeNull()
      act(() => { vi.advanceTimersByTime(300) })
      expect(view.queryByRole('status')).toBeNull()
      expect(onAddFiles).not.toHaveBeenCalled()
    } finally { vi.useRealTimers() }
  })

  it('presents file names and types with independent preview and detach controls alongside images', () => {
    const name = 'Phase-Aware_Switching_Control_for_Magnetically_Actuated_Microrobots_in_Narrow_Vessels.pdf'
    const file = {
      path: `/workspace/${name}`,
      reference: { source: 'reference', ref: `@/workspace/${name}`, label: name, clipboardText: `@/workspace/${name}` },
    }
    const onOpenFile = vi.fn()
    const onRemoveFile = vi.fn()
    const image = attachment('picture')
    const initial = props({ attachments: [image], files: [file], onOpenFile, onRemoveFile })
    const view = render(<ComposerAttachments {...initial} />)
    expect(view.getByRole('group', { name: '待发送附件' })).toBeTruthy()
    const preview = view.getByRole('button', { name: `预览 ${name}` })
    expect(preview.title).toBe(name)
    expect(preview.textContent?.trim()).toBe(`${name}PDF`)
    expect(preview.querySelector('svg')).not.toBeNull()
    expect(view.getByAltText('picture.png')).toBeTruthy()
    fireEvent.click(preview)
    expect(onOpenFile).toHaveBeenCalledWith(file.path)
    expect(view.queryByRole('dialog')).toBeNull()
    fireEvent.click(view.getByRole('button', { name: `移除 ${name}` }))
    expect(onRemoveFile).toHaveBeenCalledWith(file.path)
    expect(onOpenFile).toHaveBeenCalledTimes(1)

    view.rerender(<ComposerAttachments {...initial} locked />)
    fireEvent.click(view.getByRole('button', { name: `移除 ${name}` }))
    expect(onRemoveFile).toHaveBeenCalledTimes(1)
    fireEvent.click(view.getByRole('button', { name: `预览 ${name}` }))
    expect(onOpenFile).toHaveBeenCalledTimes(2)
  })

  it('labels extensionless files without inventing a format', () => {
    const view = render(<ComposerAttachments {...props({
      files: [{
        path: '/workspace/VERSION',
        reference: { source: 'reference', ref: '@/workspace/VERSION', label: 'VERSION', clipboardText: '@/workspace/VERSION' },
      }],
    })} />)
    expect(view.getByRole('button', { name: '预览 VERSION' }).textContent?.trim()).toBe('VERSION文件')
  })

  it('accepts file drops anywhere on the document and keeps non-file drags native', () => {
    const onAddFiles = vi.fn()
    const view = render(<div data-conversation-drop-target=""><ComposerAttachments {...props({
      onAddFiles,
      dropLimits: { count: 20, size: '5MB' },
    })} /></div>)
    const dropTarget = view.container.firstElementChild as HTMLElement

    expect(fireEvent.dragEnter(dropTarget, { dataTransfer: null })).toBe(true)
    const textTransfer = { types: ['text/plain'], files: [], dropEffect: 'none' }
    expect(fireEvent.dragEnter(dropTarget, { dataTransfer: textTransfer })).toBe(true)
    expect(fireEvent.dragOver(dropTarget, { dataTransfer: textTransfer })).toBe(true)
    expect(fireEvent.drop(dropTarget, { dataTransfer: textTransfer })).toBe(true)
    expect(view.queryByRole('status')).toBeNull()

    const pdf = new File(['report'], 'report.pdf', { type: 'application/pdf' })
    const dataTransfer = { types: ['Files'], files: [pdf], dropEffect: 'none' }
    expect(fireEvent.dragEnter(dropTarget, { dataTransfer })).toBe(false)
    expect(view.getByRole('status').textContent).toContain('拖动文件到此处上传')
    expect(view.getByRole('status').textContent).toContain('最多 20 张，每张 5MB')
    expect(fireEvent.dragOver(dropTarget, { dataTransfer })).toBe(false)
    expect(dataTransfer.dropEffect).toBe('copy')
    expect(fireEvent.drop(dropTarget, { dataTransfer })).toBe(false)
    expect(onAddFiles).toHaveBeenCalledWith([pdf])
    expect(onAddFiles).toHaveBeenCalledOnce()
    expect(view.queryByRole('status')).toBeNull()
  })

  it('tracks nested file drags and clears an aborted drag', () => {
    const view = render(<div data-conversation-drop-target=""><ComposerAttachments {...props()} /></div>)
    const dropTarget = view.container.firstElementChild as HTMLElement
    const dataTransfer = { types: ['Files'], files: [], dropEffect: 'none' }
    fireEvent.dragLeave(dropTarget, {
      dataTransfer: { types: ['text/plain'], files: [], dropEffect: 'none' },
    })
    fireEvent.dragEnter(dropTarget, { dataTransfer })
    fireEvent.dragEnter(dropTarget, { dataTransfer })
    fireEvent.dragLeave(dropTarget, { dataTransfer, clientX: 5, clientY: 5 })
    expect(view.getByRole('status')).toBeTruthy()
    fireEvent.dragLeave(dropTarget, { dataTransfer, clientX: 5, clientY: 5 })
    expect(view.queryByRole('status')).toBeNull()
    fireEvent.dragEnter(dropTarget, { dataTransfer })
    const leftViewport = new Event('dragleave', { bubbles: true, cancelable: true })
    Object.defineProperties(leftViewport, {
      dataTransfer: { value: dataTransfer },
      clientX: { value: -1 },
      clientY: { value: 5 },
    })
    fireEvent(dropTarget, leftViewport)
    expect(view.queryByRole('status')).toBeNull()
    fireEvent.dragEnter(dropTarget, { dataTransfer })
    fireEvent.dragEnd(window, { dataTransfer })
    expect(view.queryByRole('status')).toBeNull()
  })

  it('clears an OS drag returned to the desktop without dropping or firing dragend', () => {
    const onAddFiles = vi.fn()
    const view = render(<div data-conversation-drop-target=""><ComposerAttachments {...props({ onAddFiles })} /></div>)
    const target = view.container.firstElementChild as HTMLElement
    const dataTransfer = { types: ['Files'], files: [], dropEffect: 'none' }
    fireEvent.dragEnter(target, { dataTransfer })
    fireEvent.dragEnter(target, { dataTransfer })
    expect(view.getByRole('status')).toBeTruthy()
    const leave = new Event('dragleave', { bubbles: true })
    Object.defineProperties(leave, {
      relatedTarget: { value: null },
      dataTransfer: { value: { types: [], files: [] } },
      clientX: { value: 320 }, clientY: { value: 200 },
    })
    fireEvent(document.documentElement, leave)
    expect(view.queryByRole('status')).toBeNull()
    expect(onAddFiles).not.toHaveBeenCalled()
    fireEvent.dragEnter(target, { dataTransfer })
    expect(view.getByRole('status')).toBeTruthy()
    fireEvent.pointerMove(window)
    expect(view.queryByRole('status')).toBeNull()
    expect(onAddFiles).not.toHaveBeenCalled()
  })

  it('shows a blocked drop without forwarding its files', () => {
    const onAddFiles = vi.fn()
    const view = render(<div data-conversation-drop-target=""><ComposerAttachments {...props({ canAcceptDrop: false, onAddFiles })} /></div>)
    const dropTarget = view.container.firstElementChild as HTMLElement
    const image = attachment('blocked').file
    const dataTransfer = { types: ['Files'], files: [image], dropEffect: 'copy' }
    fireEvent.dragEnter(dropTarget, { dataTransfer })
    expect(view.getByRole('status').textContent).toBe('当前无法上传文件')
    fireEvent.dragOver(dropTarget, { dataTransfer })
    expect(dataTransfer.dropEffect).toBe('none')
    fireEvent.drop(dropTarget, { dataTransfer })
    expect(onAddFiles).not.toHaveBeenCalled()
    expect(view.queryByRole('status')).toBeNull()
  })

  it('isolates workspace drops, other conversations, and already claimed drops', () => {
    const first = vi.fn()
    const second = vi.fn()
    const view = render(<>
      <div data-conversation-drop-target="" data-testid="first">
        <ComposerAttachments {...props({ onAddFiles: first })} />
        <div data-workspace-file-panel="" data-testid="workspace" />
        <div data-testid="claimed" />
      </div>
      <div data-conversation-drop-target="" data-testid="second">
        <ComposerAttachments {...props({ onAddFiles: second })} />
      </div>
    </>)
    const file = new File(['report'], 'report.pdf', { type: 'application/pdf' })
    const dataTransfer = { types: ['Files'], files: [file], dropEffect: 'copy' }
    const workspace = view.getByTestId('workspace')
    fireEvent.dragEnter(workspace, { dataTransfer })
    fireEvent.drop(workspace, { dataTransfer })
    fireEvent.drop(document.body, { dataTransfer })
    expect(first).not.toHaveBeenCalled()
    expect(second).not.toHaveBeenCalled()
    expect(view.queryByRole('status')).toBeNull()

    const firstTarget = view.getByTestId('first')
    fireEvent.dragEnter(firstTarget, { dataTransfer })
    expect(firstTarget.contains(view.getByRole('status'))).toBe(true)
    const leave = new Event('dragleave', { bubbles: true, cancelable: true })
    Object.defineProperties(leave, {
      dataTransfer: { value: dataTransfer },
      relatedTarget: { value: view.getByTestId('second') },
    })
    fireEvent(firstTarget, leave)
    expect(view.queryByRole('status')).toBeNull()

    view.getByTestId('claimed').addEventListener('drop', event => { event.preventDefault() })
    fireEvent.drop(view.getByTestId('claimed'), { dataTransfer })
    expect(first).not.toHaveBeenCalled()
    fireEvent.drop(view.getByTestId('second'), { dataTransfer })
    expect(first).not.toHaveBeenCalled()
    expect(second).toHaveBeenCalledExactlyOnceWith([file])
  })

  it('routes rail removal and closes previews on Escape or attachment removal', () => {
    const onRemoveImage = vi.fn()
    const image = attachment('draft-1', 'pixel.png')
    const initial = props({ attachments: [image], onRemoveImage })
    const view = render(<ComposerAttachments {...initial} />)

    fireEvent.click(view.getByRole('button', { name: '移除图片 pixel.png' }))
    expect(onRemoveImage).toHaveBeenCalledWith(image.id)
    fireEvent.click(view.getByTitle('查看原图'))
    expect(view.getByRole('dialog', { name: '原图预览' })).toBeTruthy()
    view.rerender(<ComposerAttachments {...props({ attachments: [], onRemoveImage })} />)
    expect(view.queryByRole('dialog', { name: '原图预览' })).toBeNull()

    view.rerender(<ComposerAttachments {...initial} />)
    fireEvent.click(view.getByTitle('查看原图'))
    fireEvent.keyDown(window, { key: 'Escape' })
    expect(view.queryByRole('dialog', { name: '原图预览' })).toBeNull()
  })

  it('labels an unnamed attachment and its original-image preview', () => {
    const image = attachment('unnamed', '')
    const view = render(<ComposerAttachments {...props({ attachments: [image] })} />)
    expect(view.getByAltText('待发送图片')).toBeTruthy()
    fireEvent.click(view.getByTitle('查看原图'))
    expect(view.getByAltText('原图')).toBeTruthy()
  })
})
