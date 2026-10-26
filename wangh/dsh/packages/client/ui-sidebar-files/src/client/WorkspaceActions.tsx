/** Existing upload queue, shared menus and dialogs around the native file tree. */
import { useEffect, useRef, useState } from 'react'
import type { ReactNode } from 'react'
import { Button, Input, Menu, Modal, Tooltip, IconPaperclipOutlineRegular, IconPlusOutlineRegular,
  IconFolderCloseRegular, IconEditOutlineRegular, IconTrashOutlineRegular, IconDownloadOutlineRegular,
  uploadItemsFromFiles, uploadItemsFromDrop, uploadDirectory, fileSizeText, MAX_UPLOAD_BYTES,
} from '@deepseek-ai/dsh-client-ui-primitives'
import type { TranslateNS } from '@deepseek-ai/dsh-client-ui-slots'
import type { WorkspaceOperations } from './workspace-ops.ts'
import { useUploadQueue } from './useUploadQueue.ts'
import { UploadProgressList } from './UploadProgressList.tsx'
import { TrashConfirmation } from './TrashConfirmation.tsx'
import css from './WorkspaceActions.module.css'

/** One file-tree gesture, carrying its path and menu anchor. */
export interface EntrySelection {
  path: string
  name?: string
  shared?: boolean
  directory: boolean
  rect: { left: number; top: number; right: number; bottom: number; width: number; height: number }
}

/** File management for one tab; a remount or scope change cancels every transfer. */
export function WorkspaceActions({ root, operations, scope, selected, onDismiss, refresh, t, onDropReady }: {
  root: string; operations: WorkspaceOperations; scope: string; selected: EntrySelection | undefined;
  onDropReady: (accept: ((transfer: DataTransfer) => void) | undefined) => void;
  onDismiss: () => void; refresh: () => void; t: TranslateNS<'sidebarFiles'>
}): ReactNode {
  const lifetime = useRef<AbortController | null>(null)
  const [binding, setBinding] = useState<{ root: string; uploadEnabled: boolean; availableBytes?: number }>()
  const [open, setOpen] = useState(false)
  const [edit, setEdit] = useState<{ path: string; action: 'mkdir' | 'rename' | 'trash'; name: string }>()
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string>()
  const input = useRef<HTMLInputElement>(null), folder = useRef<HTMLInputElement>(null)
  const destination = useRef(root)
  const queue = useUploadQueue(scope)
  useEffect(() => {
    const controller = new AbortController(); lifetime.current = controller
    setBinding(undefined); setOpen(false); setEdit(undefined); setError(undefined); setBusy(false)
    void operations.binding(controller.signal).then(value => { if (!controller.signal.aborted) setBinding(value) },
      error => { if (!controller.signal.aborted) setError(error instanceof Error ? error.message : t('file.failed')) })
    return () => { controller.abort() }
  }, [operations, scope, root, t])
  const canUpload = binding?.root === root && binding.uploadEnabled
  const uploadReason = canUpload ? undefined : error ?? (binding === undefined ? t('file.checkingWorkspace')
    : binding.root !== root ? t('file.workspaceChanged') : t('file.uploadUnavailable'))
  const menuPath = selected?.path ?? root
  const directory = selected?.directory ?? true
  const close = (): void => { setOpen(false); onDismiss() }
  const upload = (items: ReturnType<typeof uploadItemsFromFiles>): void => {
    if (!canUpload || lifetime.current?.signal.aborted) { setError(uploadReason ?? t('file.uploadUnavailable')); return }
    const oversized = items.some(item => item.file.size > MAX_UPLOAD_BYTES)
    if (oversized) { setError(t('file.workspaceTooLarge')); return }
    const captured = destination.current
    queue.enqueue(items.map(({ file, relativePath }) => ({ name: relativePath,
      run: async (signal, progress) => { await operations.upload(uploadDirectory(captured, relativePath), file, signal, progress); signal.throwIfAborted(); refresh() },
    })))
  }
  useEffect(() => {
    const controller = lifetime.current
    if (!canUpload || controller === null) { onDropReady(undefined); return }
    onDropReady(transfer => {
      destination.current = root
      void uploadItemsFromDrop(transfer, { signal: controller.signal }).then(items => {
        if (!controller.signal.aborted) upload(items)
      }, reason => {
        if (!controller.signal.aborted) setError(reason instanceof Error ? reason.message : t('file.failed'))
      })
    })
    return () => { onDropReady(undefined) }
  }, [canUpload, root, operations, scope, onDropReady, queue.enqueue, refresh, t])
  const save = async (): Promise<void> => {
    const controller = lifetime.current, task = edit
    if (!task || !controller || controller.signal.aborted || busy) return
    if (task.action !== 'trash' && (!task.name.trim() || task.name.split(/[\\/]/).some(part => !part || part === '.' || part === '..')
      || task.action === 'rename' && /[\\/]/.test(task.name))) { setError(t('file.invalidName')); return }
    setBusy(true); setError(undefined)
    try {
      if (task.action === 'mkdir') await operations.mkdir(task.path, task.name.trim(), controller.signal)
      else await operations.change(task.path, task.action, task.name.trim(), controller.signal)
      if (controller.signal.aborted) return
      setEdit(undefined); refresh()
    } catch (reason) { if (!controller.signal.aborted) setError(reason instanceof Error ? reason.message : t('file.failed')) }
    finally { if (!controller.signal.aborted) setBusy(false) }
  }
  return <>
    <Menu open={open || selected !== undefined} onClose={close} portal side="bottom" align="end"
      {...(selected === undefined ? {} : { getAnchorRect: () => new DOMRect(selected.rect.left, selected.rect.top, selected.rect.width, selected.rect.height) })}
      anchor={<Tooltip label={uploadReason ?? t('file.uploadAttachments')} side="bottom"><button type="button" className={css.tool}
        aria-label={t('file.uploadAttachments')} aria-haspopup="menu" aria-expanded={open} onClick={() => { setOpen(value => !value) }}>
        <IconPaperclipOutlineRegular /></button></Tooltip>}
      items={[
        ...(!directory || uploadReason === undefined ? [] : [{ type: 'label' as const, id: 'upload-reason', text: uploadReason }]),
        ...(directory ? [
          { id: 'files', label: t('file.upload'), icon: <IconPaperclipOutlineRegular />, disabled: !canUpload },
          { id: 'folder', label: t('file.uploadFolder'), icon: <IconFolderCloseRegular />, disabled: !canUpload },
          { id: 'mkdir', label: t('file.newFolder'), icon: <IconPlusOutlineRegular /> },
        ] : [{ id: 'download', label: t('file.download'), icon: <IconDownloadOutlineRegular /> }]),
        ...(menuPath === root || selected?.shared === true ? [] : [
          { id: 'rename', label: t('file.rename'), icon: <IconEditOutlineRegular /> },
          { id: 'trash', label: t('file.trash'), icon: <IconTrashOutlineRegular /> },
        ]),
        ...(binding?.availableBytes === undefined ? [] : [{ id: 'quota', label: t('file.remaining', { size: fileSizeText(binding.availableBytes) }), disabled: true }]),
      ]} onSelect={id => {
        if (id === 'files' || id === 'folder') { destination.current = menuPath; if (canUpload) (id === 'files' ? input : folder).current?.click() }
        else if (id === 'download') { const anchor = document.createElement('a'); anchor.href = operations.download(menuPath); anchor.download = selected?.name ?? menuPath.split('/').at(-1) ?? ''; anchor.click() }
        else if (id === 'mkdir' || id === 'rename' || id === 'trash') { setError(undefined); setEdit({ path: menuPath, action: id, name: id === 'mkdir' ? '' : selected?.name ?? menuPath.split('/').at(-1) ?? '' }) }
        close()
      }} />
    <input hidden ref={input} type="file" multiple onChange={event => { upload(uploadItemsFromFiles(event.currentTarget.files ?? [])); event.currentTarget.value = '' }} />
    <input hidden ref={folder} type="file" multiple {...{ webkitdirectory: '' }} onChange={event => { upload(uploadItemsFromFiles(event.currentTarget.files ?? [])); event.currentTarget.value = '' }} />
    <div className={css.uploads}>
      <UploadProgressList rows={queue.rows} retry={queue.retry} remove={queue.remove} t={t} />
    </div>
    {error !== undefined && edit === undefined && <span className={css.error} role="alert">{error}</span>}
    <TrashConfirmation open={edit?.action === 'trash'} busy={busy}
      description={t('file.trashConfirm', { name: edit?.name ?? '' })}
      onClose={() => { setEdit(undefined) }} onConfirm={() => { void save() }} t={t}>
      {error !== undefined && <p className={css.error} role="alert">{error}</p>}
    </TrashConfirmation>
    <Modal open={edit !== undefined && edit.action !== 'trash'} title={t(edit?.action === 'mkdir' ? 'file.newFolder' : 'file.rename')}
      closeLabel={t('file.cancel')} onClose={() => { if (!busy) setEdit(undefined) }} footer={<>
        <Button variant="outline" disabled={busy} onClick={() => { setEdit(undefined) }}>{t('file.cancel')}</Button>
        <Button variant="primary" disabled={busy} onClick={() => { void save() }}>{t('file.confirm')}</Button>
      </>}>
      <Input data-modal-autofocus aria-label={t('file.name')} value={edit?.name ?? ''} disabled={busy}
          onChange={event => { if (edit) setEdit({ ...edit, name: event.currentTarget.value }) }}
          onKeyDown={event => { if (event.key === 'Enter') { event.preventDefault(); void save() } }} />
      {error !== undefined && <p className={css.error} role="alert">{error}</p>}
    </Modal>
  </>
}
