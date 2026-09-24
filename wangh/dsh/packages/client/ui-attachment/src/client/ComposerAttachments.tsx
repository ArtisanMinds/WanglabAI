import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { createPortal } from 'react-dom'
import type {
  ComposerAttachment, ComposerAttachmentsProps,
} from '@deepseek-ai/dsh-client-ui-conversation/client'
import { AttachmentRail } from '../AttachmentRail.tsx'
import type { AttachmentRailItem } from '../AttachmentRail.tsx'
import { DropOverlay } from '../DropOverlay.tsx'
import { ImageLightbox } from '../ImageLightbox.tsx'
import { attachmentRailLabels, dropOverlayLabels, lightboxLabels } from './labels.ts'
import css from './ComposerAttachments.module.css'

/** Rail item retaining its browser-owned attachment for callbacks. */
type ComposerRailItem =
  | (Extract<AttachmentRailItem, { kind: 'image' }> & { attachment: ComposerAttachment })
  | Extract<AttachmentRailItem, { kind: 'file' }>
  | Extract<AttachmentRailItem, { kind: 'upload' }>

/** Conversation-local attachment intake, thumbnails, and preview controls. */
export function ComposerAttachments({
  attachments, files, uploads, canAcceptDrop, onAddFiles, onRemoveImage, onRemoveFile, onOpenFile, onRestoreText,
  onRetryUpload, onRemoveUpload, locked, dropLimits, t,
}: ComposerAttachmentsProps) {
  const [preview, setPreview] = useState<ComposerAttachment | null>(null)
  const [dragActive, setDragActive] = useState(false)
  const anchorRef = useRef<HTMLDivElement>(null)
  const dropTargetRef = useRef<HTMLElement | null>(null)
  const dragDepth = useRef(0)
  const closePreview = useCallback(() => { setPreview(null) }, [])

  useEffect(() => {
    if (preview !== null && !attachments.some(attachment => attachment.id === preview.id)) setPreview(null)
  }, [attachments, preview])

  useEffect(() => {
    const dropTarget = anchorRef.current?.closest<HTMLElement>('[data-conversation-drop-target]') ?? anchorRef.current
    if (dropTarget === null) return
    dropTargetRef.current = dropTarget
    let dragExpiry: ReturnType<typeof setTimeout> | undefined
    const fileTransfer = (event: globalThis.DragEvent): DataTransfer | null => {
      const target = event.target instanceof Element ? event.target : null
      if (target !== null && target.closest('[data-workspace-file-panel]') !== null) return null
      const dataTransfer = event.dataTransfer
      if (dataTransfer === null || !dataTransfer.types.includes('Files')) return null
      return dataTransfer
    }
    const reset = (): void => {
      clearTimeout(dragExpiry)
      dragDepth.current = 0
      setDragActive(false)
    }
    const keepDragAlive = (): void => {
      clearTimeout(dragExpiry)
      // External drags can leave an iframe without delivering its final leave event.
      dragExpiry = setTimeout(reset, 1000)
    }
    const onDragEnter = (event: globalThis.DragEvent): void => {
      if (fileTransfer(event) === null) return
      event.preventDefault()
      dragDepth.current += 1
      setDragActive(true)
      keepDragAlive()
    }
    const onDragOver = (event: globalThis.DragEvent): void => {
      const dataTransfer = fileTransfer(event)
      if (dataTransfer === null) return
      event.preventDefault()
      dataTransfer.dropEffect = canAcceptDrop ? 'copy' : 'none'
      setDragActive(true)
      keepDragAlive()
    }
    const onDragLeave = (event: globalThis.DragEvent): void => {
      // Browsers can clear DataTransfer.types when an OS drag is cancelled.
      if (dragDepth.current === 0) return
      dragDepth.current = Math.max(0, dragDepth.current - 1)
      if (dragDepth.current === 0) reset()
      const leftViewport = event.clientX <= 0 || event.clientY <= 0
        || event.clientX >= window.innerWidth || event.clientY >= window.innerHeight
      if (leftViewport || (event.relatedTarget instanceof Node && !dropTarget.contains(event.relatedTarget))) reset()
    }
    const onWindowDragOver = (event: globalThis.DragEvent): void => {
      const target = event.target instanceof Element ? event.target : null
      if (target !== null && (!dropTarget.contains(target) || target.closest('[data-workspace-file-panel]') !== null)) reset()
    }
    const onWindowDragLeave = (event: globalThis.DragEvent): void => {
      // OS drags have no in-page source, so dragend may never fire on return to the desktop.
      if (event.relatedTarget === null && (event.target === document.documentElement
        || event.target === document.body || event.target === document
        || event.clientX <= 0 || event.clientY <= 0
        || event.clientX >= window.innerWidth || event.clientY >= window.innerHeight)) reset()
    }
    const onKeyDown = (event: globalThis.KeyboardEvent): void => {
      if (event.key === 'Escape') reset()
    }
    const onVisibility = (): void => { if (document.hidden) reset() }
    const onDrop = (event: globalThis.DragEvent): void => {
      reset()
      const dataTransfer = fileTransfer(event)
      if (dataTransfer === null || event.defaultPrevented) return
      event.preventDefault()
      event.stopPropagation()
      if (canAcceptDrop) onAddFiles([...dataTransfer.files])
    }
    dropTarget.addEventListener('dragenter', onDragEnter)
    dropTarget.addEventListener('dragover', onDragOver)
    dropTarget.addEventListener('dragleave', onDragLeave)
    dropTarget.addEventListener('drop', onDrop)
    window.addEventListener('dragend', reset)
    window.addEventListener('drop', reset, true)
    window.addEventListener('dragover', onWindowDragOver, true)
    window.addEventListener('dragleave', onWindowDragLeave, true)
    window.addEventListener('blur', reset)
    window.addEventListener('pointermove', reset)
    window.addEventListener('pointerdown', reset)
    window.addEventListener('keydown', onKeyDown)
    document.addEventListener('visibilitychange', onVisibility)
    return () => {
      clearTimeout(dragExpiry)
      dropTarget.removeEventListener('dragenter', onDragEnter)
      dropTarget.removeEventListener('dragover', onDragOver)
      dropTarget.removeEventListener('dragleave', onDragLeave)
      dropTarget.removeEventListener('drop', onDrop)
      window.removeEventListener('dragend', reset)
      window.removeEventListener('drop', reset, true)
      window.removeEventListener('dragover', onWindowDragOver, true)
      window.removeEventListener('dragleave', onWindowDragLeave, true)
      window.removeEventListener('blur', reset)
      window.removeEventListener('pointermove', reset)
      window.removeEventListener('pointerdown', reset)
      window.removeEventListener('keydown', onKeyDown)
      document.removeEventListener('visibilitychange', onVisibility)
    }
  }, [canAcceptDrop, onAddFiles])

  const railItems = useMemo<ComposerRailItem[]>(() => [...attachments.map(attachment => ({
    kind: 'image' as const,
    id: attachment.id,
    previewUrl: attachment.previewUrl,
    alt: attachment.file.name || t('image.pending'),
    removeLabel: t('image.remove', { name: attachment.file.name }),
    attachment,
  })), ...files.map((file) => {
    const name = file.pastedText === undefined ? file.reference.label : t('file.pastedText')
    const dot = name.lastIndexOf('.')
    return {
      kind: 'file' as const,
      id: `file:${file.path}`,
      path: file.path,
      fileType: file.pastedText === undefined
        ? dot > 0 && dot < name.length - 1 ? name.slice(dot + 1).toUpperCase() : t('file.unknownType')
        : t('file.pastedLines', { count: file.pastedText.lines }),
      ...(file.pastedText === undefined ? {} : { restoreLabel: t('file.pasteAsText') }),
      alt: name,
      openLabel: t('file.openNamed', { name }),
      removeLabel: t('file.removeAttachment', { name }),
    }
  }), ...uploads.filter(upload => upload.phase !== 'done').map(upload => ({
    kind: 'upload' as const,
    id: `upload:${upload.id}`,
    uploadId: upload.id,
    phase: upload.phase,
    ...(upload.percent === undefined ? {} : { percent: upload.percent }),
    alt: upload.name,
    status: upload.phase === 'error'
      ? upload.error ?? t('file.uploadFailed')
      : upload.phase === 'pending' ? t('file.uploadWaiting') : t('file.uploading'),
    retryLabel: t('file.retryUpload'),
    removeLabel: t(upload.phase === 'error' ? 'file.dismissUpload' : 'file.cancelUpload'),
  }))], [attachments, files, uploads, t])

  return (
    <div ref={anchorRef} className={css.host}>
      {dragActive && dropTargetRef.current !== null && createPortal(
        <div className={css.dropScope}>
          <DropOverlay
            disabled={!canAcceptDrop}
            labels={dropOverlayLabels(t, canAcceptDrop, dropLimits)}
          />
        </div>,
        dropTargetRef.current,
      )}
      {railItems.length > 0 && (
        <div className={css.rail}>
          <AttachmentRail
            items={railItems}
            labels={attachmentRailLabels(t, files.length > 0 || uploads.length > 0)}
            locked={locked}
            onOpen={(item) => {
              if (item.kind === 'image') setPreview(item.attachment)
              else if (item.kind === 'file') onOpenFile(item.path)
            }}
            onRemove={(item) => {
              if (item.kind === 'image') onRemoveImage(item.attachment.id)
              else if (item.kind === 'file') onRemoveFile(item.path)
              else onRemoveUpload(item.uploadId)
            }}
            onRestoreText={(item) => { if (item.kind === 'file') onRestoreText?.(item.path) }}
            onRetryUpload={(item) => { if (item.kind === 'upload') onRetryUpload(item.uploadId) }}
          />
        </div>
      )}
      {preview !== null && (
        <ImageLightbox
          src={preview.previewUrl}
          alt={preview.file.name || t('image.original')}
          labels={lightboxLabels(t)}
          onClose={closePreview}
        />
      )}
    </div>
  )
}
