/** Document drag-and-drop listeners owned by one mounted attachment view. */
import { FILE_DRAG_TOKEN_TYPE } from '@deepseek-ai/dsh-util-file-drag'
import { uploadItemsFromDrop } from '@deepseek-ai/dsh-client-ui-primitives/client'
import type { ComposerAttachmentsProps } from '@deepseek-ai/dsh-client-ui-conversation/client'

/**
 * Members of a drop that are directories. The `File` a directory drop yields
 * is indistinguishable from an empty file, so the entry API is the only
 * source of that fact; browsers without it report no directories.
 */
function droppedDirectories(dataTransfer: DataTransfer, files: readonly File[]): ReadonlySet<File> {
  const directories = new Set<File>()
  let fileIndex = 0
  for (const item of dataTransfer.items) {
    if (item.kind !== 'file') continue
    const file = files[fileIndex++]
    if (typeof item.webkitGetAsEntry !== 'function') continue
    if (item.webkitGetAsEntry()?.isDirectory !== true) continue
    if (file !== undefined) directories.add(file)
  }
  return directories
}

/**
 * Install one attachment view's file-drop listeners. Modal dialogs keep file drops
 * with local handlers; unclaimed drops cannot attach behind them or open in the browser.
 * @param canAcceptDrop - whether this view accepts the dropped files.
 * @param onAddFiles - attachment intake callback.
 * @param dragDepth - the view's retained nested-drag counter.
 * @param setDragActive - publish whether a file drag is active.
 * @param readFileDrag - resolve a shared drag token to its retained browser file.
 * @returns cleanup for exactly these listeners.
 */
export function installDocumentDropEvents(
  canAcceptDrop: ComposerAttachmentsProps['canAcceptDrop'],
  onAddFiles: ComposerAttachmentsProps['onAddFiles'],
  dragDepth: { current: number },
  setDragActive: (active: boolean) => void,
  readFileDrag: (transfer: DataTransfer) => File | undefined,
  onError?: (message: string) => void,
  region?: HTMLElement,
): () => void {
  const lifetime = new AbortController()
  const fileTransfer = (event: globalThis.DragEvent): DataTransfer | null => {
    if (region !== undefined && (!(event.target instanceof Node) || !region.contains(event.target))) return null
    const dataTransfer = event.dataTransfer
    if (dataTransfer === null || (!dataTransfer.types.includes('Files') && !dataTransfer.types.includes(FILE_DRAG_TOKEN_TYPE))) return null
    if (dataTransfer.types.includes(FILE_DRAG_TOKEN_TYPE)
      && (event.target as Partial<Element>).closest?.('[data-composer-card]') == null) return null
    return dataTransfer
  }
  const reset = (): void => {
    if (dragDepth.current === 0) return
    dragDepth.current = 0
    setDragActive(false)
  }
  const guardModal = (event: globalThis.DragEvent, dataTransfer: DataTransfer): boolean => {
    if (document.querySelector('[role="dialog"][aria-modal="true"]') === null) return false
    reset()
    if (event.type === 'dragover' && !event.defaultPrevented) dataTransfer.dropEffect = 'none'
    event.preventDefault()
    return true
  }
  const onDragEnter = (event: globalThis.DragEvent): void => {
    const dataTransfer = fileTransfer(event)
    if (dataTransfer === null || guardModal(event, dataTransfer)) return
    event.preventDefault()
    dragDepth.current += 1
    if (!dataTransfer.types.includes(FILE_DRAG_TOKEN_TYPE)) setDragActive(true)
  }
  const onDragOver = (event: globalThis.DragEvent): void => {
    const dataTransfer = fileTransfer(event)
    if (dataTransfer === null || guardModal(event, dataTransfer)) return
    event.preventDefault()
    if (dragDepth.current === 0 && !dataTransfer.types.includes(FILE_DRAG_TOKEN_TYPE)) {
      dragDepth.current = 1
      setDragActive(true)
    }
    dataTransfer.dropEffect = canAcceptDrop ? 'copy' : 'none'
  }
  const outsideRegion = (event: globalThis.DragEvent): void => {
    if (region !== undefined && (!(event.target instanceof Node) || !region.contains(event.target))) reset()
  }
  const onDragLeave = (event: globalThis.DragEvent): void => {
    if (dragDepth.current === 0) return
    const leftDocument = event.relatedTarget === null && (
      event.target === document.documentElement || event.target === document.body || event.target === document
      || event.clientX <= 0 || event.clientY <= 0
      || event.clientX >= window.innerWidth || event.clientY >= window.innerHeight
    )
    if (leftDocument) { reset(); return }
    if (region !== undefined && event.relatedTarget instanceof Node && !region.contains(event.relatedTarget)) { reset(); return }
    const dataTransfer = fileTransfer(event)
    if (dataTransfer === null || guardModal(event, dataTransfer)) return
    dragDepth.current = Math.max(0, dragDepth.current - 1)
    if (dragDepth.current === 0) setDragActive(false)
  }
  const cancelKey = (event: KeyboardEvent): void => { if (event.key === 'Escape') reset() }
  const visibility = (): void => { if (document.hidden) reset() }
  const onDrop = (event: globalThis.DragEvent): void => {
    const dataTransfer = fileTransfer(event)
    if (dataTransfer === null || guardModal(event, dataTransfer)) return
    event.preventDefault()
    reset()
    if (canAcceptDrop) {
      if (dataTransfer.types.includes(FILE_DRAG_TOKEN_TYPE)) {
        const image = readFileDrag(dataTransfer)
        if (image !== undefined) onAddFiles([image], new Set())
        return
      }
      if ((globalThis as { __DSH_EMBEDDED__?: boolean }).__DSH_EMBEDDED__ === true) {
        // One extra item lets the intake owner reject an oversized batch without walking the entire folder.
        void uploadItemsFromDrop(dataTransfer, { maxFiles: 21, signal: lifetime.signal }).then(items => {
          if (!lifetime.signal.aborted) onAddFiles(items.map(item => item.file))
        }, error => { if (!lifetime.signal.aborted) onError?.(error instanceof Error ? error.message : String(error)) })
      } else {
        const files = [...dataTransfer.files]
        onAddFiles(files, droppedDirectories(dataTransfer, files))
      }
    }
  }
  document.addEventListener('dragenter', onDragEnter)
  document.addEventListener('dragover', onDragOver)
  document.addEventListener('dragleave', onDragLeave)
  document.addEventListener('drop', onDrop)
  // An upload region can own the drop and stop it before document intake.
  window.addEventListener('drop', reset, true)
  window.addEventListener('dragenter', outsideRegion, true)
  window.addEventListener('dragover', outsideRegion, true)
  window.addEventListener('dragend', reset)
  window.addEventListener('blur', reset)
  window.addEventListener('pointermove', reset)
  window.addEventListener('pointerdown', reset)
  window.addEventListener('keydown', cancelKey, true)
  document.addEventListener('visibilitychange', visibility)
  return () => {
    lifetime.abort()
    document.removeEventListener('dragenter', onDragEnter)
    document.removeEventListener('dragover', onDragOver)
    document.removeEventListener('dragleave', onDragLeave)
    document.removeEventListener('drop', onDrop)
    window.removeEventListener('drop', reset, true)
    window.removeEventListener('dragenter', outsideRegion, true)
    window.removeEventListener('dragover', outsideRegion, true)
    window.removeEventListener('dragend', reset)
    window.removeEventListener('blur', reset)
    window.removeEventListener('pointermove', reset)
    window.removeEventListener('pointerdown', reset)
    window.removeEventListener('keydown', cancelKey, true)
    document.removeEventListener('visibilitychange', visibility)
  }
}
