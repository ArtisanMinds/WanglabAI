/** The host Folder selector is separate from the permission preset control. */
import { useEffect, useState } from 'react'
import {
  IconCheckOutlineRegular, IconCloseOutlineRegular, IconFolderCloseRegular, IconPlusOutlineRegular, IconSearchOutlineRegular,
  Menu, MenuItemButton, Tooltip,
} from '@deepseek-ai/dsh-client-ui-primitives'
import type { PropsRuntime, PropsLocale, InjectFace } from '@deepseek-ai/dsh-client-ui-slots'
import type { installEmbeddedWorkspace, Subdirectory } from '../embedded-workspace.ts'
import { WorkspaceChip } from './EmptyHero.tsx'
import css from './EmbeddedWorkspaceSeat.module.css'

export interface EmbeddedWorkspaceInjected {
  hooks: { folderBinding: ReturnType<typeof installEmbeddedWorkspace>['state'] }
  selectFolder: (folderId: string | null) => Promise<void>
  /** Existing directories inside Folders that can become Folders; read when the menu opens. */
  listSubdirectories: (signal: AbortSignal) => Promise<readonly Subdirectory[]>
  selectSubdirectory: (directory: Subdirectory) => Promise<void>
  createFolder: () => void
}
type Props = PropsRuntime<'conversation.hero.workspace'> & PropsLocale<'conversation'> & InjectFace<EmbeddedWorkspaceInjected>

/** One picker row: a Folder, or a plain directory inside one that becomes a Folder when chosen. */
type Choice = { key: string; label: string; folderId: string } | { key: string; label: string; directory: Subdirectory }

/** Render host-owned folder choices before the first admitted prompt: a searchable, scrolling
 * folder list with "New folder" and "Don't use a folder" pinned below it.
 * @param props - binding, Session state, selection callback, and locale.
 * @returns the composer folder selector and any selection failure.
 */
export function EmbeddedWorkspaceSeat({
  useFolderBinding, selectFolder, listSubdirectories, selectSubdirectory, createFolder, disabled = false, t,
}: Props) {
  const { binding, pending } = useFolderBinding(state => state)
  const [open, setOpen] = useState(false)
  const [query, setQuery] = useState('')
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
  const close = (): void => { setOpen(false); setQuery('') }
  const fail = (reason: unknown): void => { setError(reason instanceof Error ? reason.message : String(reason)) }
  const choices: Choice[] = binding.folders.flatMap((folder) => {
    const name = folder.label ?? folder.name
    return [
      { key: `folder:${folder.id}`, label: name, folderId: folder.id },
      ...subdirectories.filter(directory => directory.parentId === folder.id)
        .map(directory => ({ key: `directory:${folder.id}/${directory.name}`, label: `${name} / ${directory.name}`, directory })),
    ]
  })
  const needle = query.trim().toLocaleLowerCase()
  const visible = needle === '' ? choices : choices.filter(choice => choice.label.toLocaleLowerCase().includes(needle))
  const choose = (choice: Choice): void => {
    close()
    if ('directory' in choice) void selectSubdirectory(choice.directory).catch(fail)
    else void selectFolder(choice.folderId).catch(fail)
  }
  return <>
    <Menu open={menuOpen} onClose={close} side="top" portal listClassName={css.menu}
      anchor={<Tooltip label={locked ? t('workspace.bindingLocked') : label} side="top">
        <WorkspaceChip label={label} disabled={unavailable} menuOpen={menuOpen}
          onClick={() => { setError(null); if (menuOpen) close(); else setOpen(true) }} t={t} />
      </Tooltip>}
      footer={[
        { id: 'create', label: t('workspace.createFolder'), icon: <IconPlusOutlineRegular /> },
        ...binding.folderId === null ? [] : [{ id: 'none', label: t('workspace.workWithoutFolder'), icon: <IconCloseOutlineRegular /> }],
      ]}
      onSelect={(id) => {
        if (unavailable) return
        close()
        if (id === 'create') createFolder()
        else void selectFolder(null).catch(fail)
      }}>
      <label className={css.search}>
        <IconSearchOutlineRegular size={16} aria-hidden />
        <input type="search" value={query} placeholder={t('workspace.searchFolders')} aria-label={t('workspace.searchFolders')}
          autoFocus onChange={(event) => { setQuery(event.target.value) }} />
      </label>
      <div className={css.choices} role="presentation">
        {visible.map((choice) => {
          const current = 'folderId' in choice && choice.folderId === binding.folderId
          return (
            <MenuItemButton key={choice.key} icon={<IconFolderCloseRegular />} current={current} onSelect={() => { choose(choice) }}>
              <span className={css.choice}>
                <span className={css.choiceName}>{choice.label}</span>
                {current && <IconCheckOutlineRegular size={14} aria-hidden />}
              </span>
            </MenuItemButton>
          )
        })}
        {visible.length === 0 && <div className={css.empty}>{t('workspace.noFolderMatches')}</div>}
      </div>
    </Menu>
    {error !== null && <span role="alert">{error}</span>}
  </>
}
