/** Existing upload queue, shared menus and dialogs around the native file tree. */
import { useEffect, useRef, useState } from 'react'
import type { ReactNode } from 'react'
import type { MenuEntry } from '@deepseek-ai/dsh-client-ui-primitives/client'
import { Button, Input, Menu, Modal, Tooltip, IconPaperclipOutlineRegular, IconPlusOutlineRegular,
  IconFolderCloseRegular, IconEditOutlineRegular, IconTrashOutlineRegular, IconDownloadOutlineRegular, IconChevronRightOutlineRegular, IconChevronLeftOutlineRegular,
  uploadItemsFromFiles, uploadItemsFromDrop, fileSizeText, MAX_UPLOAD_BYTES,
} from '@deepseek-ai/dsh-client-ui-primitives/client'
import type { TranslateNS } from '@deepseek-ai/dsh-client-ui-slots/client'
import type { WorkspaceOperations } from './workspace-ops.ts'
import { useUploadQueue } from './useUploadQueue.ts'
import { UploadProgressList } from './UploadProgressList.tsx'
import css from './WorkspaceActions.module.css'

/** One file-tree gesture, carrying its path and menu anchor. */
export interface EntrySelection {
  path: string
  name?: string
  shared?: boolean
  directory: boolean
  rect: { left: number; top: number; right: number; bottom: number; width: number; height: number }
}

/** File management for one tab; a remount or scope change cancels every transfer. Trash is the owner's undoable batch. */
export function WorkspaceActions({ root, operations, scope, selected, onDismiss, onTrash, onDownload, refresh, t, onDropReady, directories = [], onBrowse }: {
  root: string
  directories?: readonly { path: string; name: string; parent: string }[]
  onBrowse?: (path: string) => void
  operations: WorkspaceOperations
  scope: string
  selected: EntrySelection | undefined
  onDropReady: (accept: ((transfer: DataTransfer, directory?: string) => void) | undefined) => void
  onDismiss: () => void
  onTrash: (entry: EntrySelection) => void
  onDownload: (entry: { path: string; name: string; directory: boolean }) => void
  refresh: () => void
  t: TranslateNS<'sidebarFiles'>
}): ReactNode {
  const lifetime = useRef<AbortController | null>(null)
  const [binding, setBinding] = useState<{ root: string; uploadEnabled: boolean; availableBytes?: number }>()
  const [open, setOpen] = useState(false)
  const [edit, setEdit] = useState<{ path: string; action: 'create' | 'mkdir' | 'rename' | 'move'; name: string; directory?: boolean }>()
  const selectRename = useRef(false)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string>()
  const input = useRef<HTMLInputElement>(null), folder = useRef<HTMLInputElement>(null)
  const destination = useRef(root)
  const queue = useUploadQueue(scope)
  useEffect(() => {
    const controller = new AbortController(); lifetime.current = controller
    setBinding(undefined); setOpen(false); setEdit(undefined); setError(undefined); setBusy(false)
    void operations.binding(controller.signal).then((value) => { if (!controller.signal.aborted) setBinding(value) },
      (error) => { if (!controller.signal.aborted) setError(error instanceof Error ? error.message : t('file.failed')) })
    return () => { controller.abort() }
  }, [operations, scope, root, t])
  const canUpload = binding?.root === root && binding.uploadEnabled
  const uploadReason = canUpload ? undefined : error ?? (binding === undefined ? t('file.checkingWorkspace')
    : binding.root !== root ? t('file.workspaceChanged') : t('file.uploadUnavailable'))
  const menuPath = selected?.path ?? root
  const directory = selected?.directory ?? true
  const close = (): void => { setOpen(false); onDismiss() }
  const upload = (items: ReturnType<typeof uploadItemsFromFiles>, captured = destination.current): void => {
    if (!canUpload || lifetime.current?.signal.aborted) { setError(uploadReason ?? t('file.uploadUnavailable')); return }
    const oversized = items.some(item => item.file.size > MAX_UPLOAD_BYTES)
    if (oversized) { setError(t('file.workspaceTooLarge')); return }
    queue.enqueue(items.map(({ file, relativePath }) => ({ name: relativePath,
      run: async (signal, progress) => { await operations.upload(captured, file, signal, progress, relativePath); signal.throwIfAborted(); refresh() },
    })))
  }
  useEffect(() => {
    const controller = lifetime.current
    if (!canUpload || controller === null) { onDropReady(undefined); return }
    onDropReady((transfer, captured = root) => {
      void uploadItemsFromDrop(transfer, { signal: controller.signal }).then((items) => {
        if (!controller.signal.aborted) upload(items, captured)
      }, (reason) => {
        if (!controller.signal.aborted) setError(reason instanceof Error ? reason.message : t('file.failed'))
      })
    })
    return () => { onDropReady(undefined) }
  }, [canUpload, root, operations, scope, onDropReady, queue.enqueue, refresh, t])
  const save = async (): Promise<void> => {
    const controller = lifetime.current, task = edit
    if (!task || !controller || controller.signal.aborted || busy) return
    if (task.action !== 'move' && (!task.name.trim() || task.name.split(/[\\/]/).some(part => !part || part === '.' || part === '..')
      || (task.action === 'rename' || task.action === 'create') && /[\\/]/.test(task.name))) { setError(t('file.invalidName')); return }
    setBusy(true); setError(undefined)
    try {
      if (task.action === 'create') await operations.createFile(task.path, task.name.trim(), controller.signal)
      else if (task.action === 'mkdir') await operations.mkdir(task.path, task.name.trim(), controller.signal)
      else await operations.change(task.path, task.action, task.action === 'move' ? task.name : task.name.trim(), controller.signal)
      if (controller.signal.aborted) return
      setEdit(undefined); refresh()
    } catch (reason) { if (!controller.signal.aborted) setError(reason instanceof Error ? reason.message : t('file.failed')) }
    finally { if (!controller.signal.aborted) setBusy(false) }
  }
  const menu = {
    onClose: close,
    items: [
      ...(!directory || uploadReason === undefined ? [] : [{ type: 'label' as const, id: 'upload-reason', text: uploadReason }]),
      ...(directory ? [
        { id: 'create', label: t('file.newFile'), icon: <IconPlusOutlineRegular />, disabled: !canUpload },
        { id: 'mkdir', label: t('file.newFolder'), icon: <IconFolderCloseRegular /> },
        { id: 'files', label: t('file.upload'), icon: <IconPaperclipOutlineRegular />, disabled: !canUpload },
        { id: 'folder', label: t('file.uploadFolder'), icon: <IconFolderCloseRegular />, disabled: !canUpload },
      ] : [{ id: 'download', label: t('file.download'), icon: <IconDownloadOutlineRegular /> }]),
      ...(menuPath === root || selected?.shared === true ? [] : [
        ...(onBrowse === undefined ? [] : [{ id: 'move', label: t('file.move'), icon: <IconFolderCloseRegular /> }]),
        { id: 'rename', label: t('file.rename'), icon: <IconEditOutlineRegular /> },
        { id: 'trash', label: t('file.trash'), icon: <IconTrashOutlineRegular /> },
      ]),
      ...(binding?.availableBytes === undefined ? [] : [{ id: 'quota', label: t('file.remaining', { size: fileSizeText(binding.availableBytes) }), disabled: true }]),
    ] satisfies MenuEntry[],
    onSelect: (id: string) => {
      if (id === 'files' || id === 'folder') { destination.current = menuPath; if (canUpload) (id === 'files' ? input : folder).current?.click() }
      else if (id === 'download') onDownload({ path: menuPath, name: selected?.name ?? menuPath.split('/').at(-1) ?? '', directory })
      else if (id === 'trash') { if (selected !== undefined) onTrash(selected) }
      else if (id === 'move') { setError(undefined); setEdit({ path: menuPath, action: 'move', name: root }); onBrowse?.(root) }
      else if (id === 'create' || id === 'mkdir' || id === 'rename') { selectRename.current = id === 'rename'; setError(undefined); setEdit({ path: menuPath, action: id, directory, name: id === 'rename' ? selected?.name ?? menuPath.split('/').at(-1) ?? '' : '' }) }
      close()
    },
  }
  return <>
    <Menu {...menu} open={open && selected === undefined} portal side="bottom" align="end"
      anchor={<Tooltip label={t('file.actions')} side="bottom"><button type="button" className={css.tool}
        aria-label={t('file.actions')} aria-haspopup="menu" aria-expanded={open && selected === undefined} onClick={() => { setOpen(value => !value) }}>
        <IconPlusOutlineRegular /></button></Tooltip>} />
    <Menu {...menu} open={selected !== undefined} portal contextual autoFocus anchor={null} align="end"
      anchorPoint={{ x: selected?.rect.right ?? 0, y: selected?.rect.bottom ?? 0 }} />
    <input hidden ref={input} type="file" multiple onChange={(event) => { upload(uploadItemsFromFiles(event.currentTarget.files ?? [])); event.currentTarget.value = '' }} />
    <input hidden ref={folder} type="file" multiple {...{ webkitdirectory: '' }} onChange={(event) => { upload(uploadItemsFromFiles(event.currentTarget.files ?? [])); event.currentTarget.value = '' }} />
    <div className={css.uploads}>
      <UploadProgressList rows={queue.rows} retry={queue.retry} remove={queue.remove} t={t} />
    </div>
    {error !== undefined && edit === undefined && <Tooltip label={error} side="bottom" portal>
      <span className={`${css.error} ${css.headerError}`} role="alert" tabIndex={0}>{error}</span>
    </Tooltip>}
    <Modal open={edit !== undefined} title={t(edit?.action === 'move' ? 'file.move' : edit?.action === 'mkdir' ? 'file.newFolder' : edit?.action === 'create' ? 'file.newFile' : 'file.rename')}
      closeLabel={t('file.cancel')} onClose={() => { if (!busy) setEdit(undefined) }} footer={<>
        <Button variant="outline" disabled={busy} onClick={() => { setEdit(undefined) }}>{t('file.cancel')}</Button>
        <Button variant="primary" disabled={busy} onClick={() => { void save() }}>{t(edit?.action === 'move' ? 'file.moveHere' : 'file.confirm')}</Button>
      </>}>
      {edit?.action === 'move' ? <div className={css.destinations}>
        <div className={css.destinationPath}>{edit.name === root ? t('file.workspaceRoot') : edit.name.slice(root.length + 1)}</div>
        {edit.name !== root && <Button variant="ghost" icon={<IconChevronLeftOutlineRegular />} onClick={() => {
          const parent = edit.name.slice(0, edit.name.lastIndexOf('/')) || root
          setEdit({ ...edit, name: parent }); onBrowse?.(parent)
        }}>{t('file.parentFolder')}</Button>}
        {directories.filter(item => item.parent === edit.name && item.path !== edit.path && !item.path.startsWith(`${edit.path}/`))
          .map(item => <Button key={item.path} variant="ghost" icon={<IconFolderCloseRegular />} onClick={() => {
            setEdit({ ...edit, name: item.path }); onBrowse?.(item.path)
          }}><span className={css.destinationName}>{item.name}</span><IconChevronRightOutlineRegular /></Button>)}
      </div> : <Input data-modal-autofocus aria-label={t('file.name')} value={edit?.name ?? ''} disabled={busy}
        onFocus={(event) => {
          if (!selectRename.current) return
          selectRename.current = false
          const value = event.currentTarget.value
          const extension = edit?.directory ? -1 : value.lastIndexOf('.')
          event.currentTarget.setSelectionRange(0, extension > 0 ? extension : value.length)
        }}
        onChange={(event) => { if (edit) setEdit({ ...edit, name: event.currentTarget.value }) }}
        onKeyDown={(event) => {
          if (event.key !== 'Enter' || event.nativeEvent.isComposing || Reflect.get(event.nativeEvent, 'keyCode') === 229) return
          event.preventDefault()
          void save()
        }} />}
      {error !== undefined && <p className={css.error} role="alert">{error}</p>}
    </Modal>
  </>
}
