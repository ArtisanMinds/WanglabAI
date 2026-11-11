/** The host Folder selector is separate from the permission preset control. */
import { useEffect, useState } from 'react'
import { IconFolderCloseRegular, IconPlusOutlineRegular, Menu, Tooltip } from '@deepseek-ai/dsh-client-ui-primitives'
import type { PropsRuntime, PropsLocale, InjectFace } from '@deepseek-ai/dsh-client-ui-slots'
import type { installEmbeddedWorkspace, Subdirectory } from '../embedded-workspace.ts'
import { WorkspaceChip } from './EmptyHero.tsx'

export interface EmbeddedWorkspaceInjected {
  hooks: { folderBinding: ReturnType<typeof installEmbeddedWorkspace>['state'] }
  selectFolder: (folderId: string | null) => Promise<void>
  /** Existing directories inside Folders that can become Folders; read when the menu opens. */
  listSubdirectories: (signal: AbortSignal) => Promise<readonly Subdirectory[]>
  selectSubdirectory: (directory: Subdirectory) => Promise<void>
  createFolder: () => void
}
type Props = PropsRuntime<'conversation.hero.workspace'> & PropsLocale<'conversation'> & InjectFace<EmbeddedWorkspaceInjected>

/** Render host-owned folder choices before the first admitted prompt.
 * @param props - binding, Session state, selection callback, and locale.
 * @returns the composer folder selector and any selection failure.
 */
export function EmbeddedWorkspaceSeat({
  useFolderBinding, selectFolder, listSubdirectories, selectSubdirectory, createFolder, disabled = false, t,
}: Props) {
  const { binding, pending } = useFolderBinding(state => state)
  const [open, setOpen] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [subdirectories, setSubdirectories] = useState<readonly Subdirectory[]>([])
  useEffect(() => {
    if (!open) return
    const controller = new AbortController()
    listSubdirectories(controller.signal).then(setSubdirectories, () => { /* Optional choices: the menu keeps its Folders. */ })
    return () => { controller.abort() }
  }, [open, listSubdirectories])
  if (binding === null) return null
  const selected = binding.folders.find(folder => folder.id === binding.folderId)
  const label = selected?.label ?? selected?.name ?? t('workspace.conversationScope')
  const locked = binding.locked
  const unavailable = disabled || locked || pending
  const menuOpen = open && !unavailable
  const selectedId = binding.folderId === null ? 'none' : `folder:${binding.folderId}`
  return <>
    <Menu open={menuOpen} onClose={() => { setOpen(false) }} side="top" portal selectedId={selectedId}
      anchor={<Tooltip label={locked ? t('workspace.bindingLocked') : label} side="top">
        <WorkspaceChip label={label} disabled={unavailable} menuOpen={menuOpen}
          onClick={() => { setError(null); setOpen(value => !value) }} t={t} />
      </Tooltip>}
      items={[
        { id: 'none', label: t('workspace.conversationScope'), icon: <IconFolderCloseRegular /> },
        ...binding.folders.flatMap(folder => [
          { id: `folder:${folder.id}`, label: folder.label ?? folder.name, icon: <IconFolderCloseRegular /> },
          ...subdirectories.filter(directory => directory.parentId === folder.id).map((directory, index) => ({
            id: `directory:${folder.id}:${index}`, label: `${folder.label ?? folder.name} / ${directory.name}`, icon: <IconFolderCloseRegular />,
          })),
        ]),
        { id: 'create', label: t('workspace.createFolder'), icon: <IconPlusOutlineRegular /> },
      ]}
      onSelect={(id) => {
        if (unavailable) return
        setOpen(false)
        if (id === 'create') { createFolder(); return }
        const fail = (reason: unknown): void => { setError(reason instanceof Error ? reason.message : String(reason)) }
        if (id.startsWith('directory:')) {
          const [, parentId, index] = id.split(':')
          const directory = subdirectories.filter(item => item.parentId === parentId)[Number(index)]
          if (directory !== undefined) void selectSubdirectory(directory).catch(fail)
          return
        }
        void selectFolder(id === 'none' ? null : id.slice('folder:'.length)).catch(fail)
      }} />
    {error !== null && <span role="alert">{error}</span>}
  </>
}
