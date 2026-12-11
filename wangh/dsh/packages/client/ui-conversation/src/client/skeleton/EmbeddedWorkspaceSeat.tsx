/** The host Folder selector is separate from the permission preset control. */
import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import {
  IconCheckOutlineRegular, IconCloseOutlineRegular, IconChevronRightOutlineRegular, IconChevronLeftOutlineRegular, IconFolderCloseRegular, IconPlusOutlineRegular, IconSearchOutlineRegular,
  Menu, MenuItemButton, Tooltip,
} from '@deepseek-ai/dsh-client-ui-primitives/client'
import type { PropsRuntime, PropsLocale, InjectFace } from '@deepseek-ai/dsh-client-ui-slots/client'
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
type Choice = { key: string; name: string; label: string; parentId: string | null } & ({ folderId: string } | { directory: Subdirectory })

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
  const [parentId, setParentId] = useState<string | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [subdirectories, setSubdirectories] = useState<readonly Subdirectory[]>([])
  useEffect(() => {
    if (!open) return
    const controller = new AbortController()
    listSubdirectories(controller.signal).then(setSubdirectories, () => { /* Optional choices: the menu keeps its Folders. */ })
    return () => { controller.abort() }
  }, [open, listSubdirectories])
  const searchRef = useRef<HTMLInputElement>(null)
  const listRef = useRef<HTMLDivElement | null>(null)
  const scrollPositions = useRef(new Map<string | null, number>())
  const restoreList = useCallback((element: HTMLDivElement | null) => {
    listRef.current = element
    if (element !== null) element.scrollTop = scrollPositions.current.get(parentId) ?? 0
  }, [parentId])
  const { choices, parents, rows } = useMemo(() => {
    const children = new Map<string, Subdirectory[]>()
    for (const directory of subdirectories) {
      const group = children.get(directory.parentId) ?? []
      group.push(directory)
      children.set(directory.parentId, group)
    }
    const choices: Choice[] = (binding?.folders ?? []).flatMap(folder => {
      const label = folder.label?.trim() || folder.name
      return [
        { key: `folder:${folder.id}`, name: folder.name, label, folderId: folder.id, parentId: folder.parentId ?? null },
        ...(children.get(folder.id) ?? []).map(directory => ({
          key: `directory:${folder.id}/${directory.name}`, name: directory.name,
          label: `${label} / ${directory.name}`, parentId: folder.id, directory,
        })),
      ]
    })
    const counts = new Map<string | null, number>()
    for (const choice of choices) counts.set(choice.parentId, (counts.get(choice.parentId) ?? 0) + 1)
    return { choices, parents: new Set(counts.keys()), rows: Math.min(8, Math.max(1, ...counts.values())) }
  }, [binding?.folders, subdirectories])
  if (binding === null) return <WorkspaceChip disabled t={t} />
  const selected = binding.folders.find(folder => folder.id === binding.folderId)
  const label = selected?.label?.trim() || selected?.name || t('workspace.defaultName')
  const locked = binding.locked
  const unavailable = disabled || locked || pending
  const menuOpen = open && !unavailable
  const close = (): void => { setOpen(false); setQuery(''); setParentId(null); scrollPositions.current.clear() }
  const fail = (reason: unknown): void => { setError(reason instanceof Error ? reason.message : String(reason)) }
  const needle = query.trim().toLocaleLowerCase()
  const visible = choices.filter(choice => needle === '' ? choice.parentId === parentId : choice.label.toLocaleLowerCase().includes(needle))
  const parent = binding.folders.find(folder => folder.id === parentId)
  const navigate = (next: string | null): void => {
    scrollPositions.current.set(parentId, listRef.current?.scrollTop ?? 0)
    setParentId(next)
    setQuery('')
    searchRef.current?.focus({ preventScroll: true })
  }
  const choose = (choice: Choice): void => {
    close()
    if ('directory' in choice) void selectSubdirectory(choice.directory).catch(fail)
    else void selectFolder(choice.folderId).catch(fail)
  }
  return <>
    <Menu open={menuOpen} onClose={close} side="top" portal className={css.trigger} listClassName={css.menu}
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
      <div className={css.search}>
        {parent === undefined ? <IconSearchOutlineRegular size={16} aria-hidden /> :
          <Tooltip label={t('workspace.backToParent')}>
            <button type="button" role="menuitem" className={css.back} aria-label={t('workspace.backToParent')}
              onClick={() => { navigate(parent.parentId ?? null) }}><IconChevronLeftOutlineRegular size={16} /></button>
          </Tooltip>}
        <input ref={searchRef} type="search" value={query} placeholder={t('workspace.searchFolders')} aria-label={t('workspace.searchFolders')}
          autoFocus onChange={(event) => { setQuery(event.target.value); if (listRef.current !== null) listRef.current.scrollTop = 0 }} />
      </div>
      <div key={parentId ?? 'root'} className={css.choices} role="presentation"
        style={{ height: `min(${rows * 34}px, max(34px, calc(var(--dsh-anchored-max-height, 100dvh) - 132px)))` }}
        ref={restoreList}>
        {visible.map((choice) => {
          const current = 'folderId' in choice && choice.folderId === binding.folderId
          return (
            <div key={choice.key} className={css.choiceRow}>
            <MenuItemButton icon={<IconFolderCloseRegular />} current={current} onSelect={() => { choose(choice) }}>
              <span className={css.choice}>
                <span className={css.choiceName}>{needle === '' ? choice.name : choice.label}</span>
                {current && <IconCheckOutlineRegular size={14} aria-hidden />}
              </span>
            </MenuItemButton>
            {'folderId' in choice && parents.has(choice.folderId) && <Tooltip label={t('workspace.openFolder', { name: choice.name })}>
              <button type="button" role="menuitem" className={css.drill} aria-label={t('workspace.openFolder', { name: choice.name })}
                onClick={() => { navigate(choice.folderId) }}><IconChevronRightOutlineRegular size={14} /></button>
            </Tooltip>}
            </div>
          )
        })}
        {visible.length === 0 && <div className={css.empty}>{t('workspace.noFolderMatches')}</div>}
      </div>
    </Menu>
    {error !== null && <span role="alert">{error}</span>}
  </>
}
