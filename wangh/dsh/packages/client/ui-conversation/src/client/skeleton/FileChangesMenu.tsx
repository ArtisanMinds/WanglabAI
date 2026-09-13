import { useEffect, useState } from 'react'
import { DiffBlock, IconBranchOutline16, LinkIcon, classifyLinkPath, Menu, Modal, Tooltip } from '@deepseek-ai/dsh-client-ui-primitives'
import type { TranslateNS } from '@deepseek-ai/dsh-client-ui-slots'
import type { WorkspaceFileChange, WorkspaceManualFileChange } from '../contract/slots.ts'
import css from './WorkspaceFilePanel.module.css'

const emptyManualChanges: readonly WorkspaceManualFileChange[] = []

/** Reuse native tool details and the shared diff modal for successful manual saves. */
export function FileChangesMenu({ listChanges, manualChanges = emptyManualChanges, onOpenChange, revision, t }: {
  listChanges: () => WorkspaceFileChange[]
  manualChanges?: readonly WorkspaceManualFileChange[] | undefined
  onOpenChange: (change: WorkspaceFileChange) => void
  revision?: number | undefined
  t: TranslateNS<'conversation'>
}) {
  const [open, setOpen] = useState(false)
  const [changes, setChanges] = useState<(WorkspaceFileChange | WorkspaceManualFileChange)[]>([])
  const [manualPreview, setManualPreview] = useState<WorkspaceManualFileChange | null>(null)
  useEffect(() => {
    if (open) setChanges([...listChanges(), ...manualChanges].sort((left, right) => right.time - left.time))
  }, [open, revision, listChanges, manualChanges])
  return <><Menu
    open={open}
    portal
    compact
    align="end"
    anchor={<Tooltip label={t('file.changes')} side="bottom">
      <button type="button" className={css.iconButton} aria-label={t('file.changes')}
        aria-expanded={open} onClick={() => {
          setOpen(!open)
        }}><IconBranchOutline16 /></button>
    </Tooltip>}
    items={changes.length === 0
      ? [{ type: 'label', id: 'empty', text: t('file.noChanges') }]
      : changes.map((change, index) => ({
        id: String(index),
        label: `${change.path.split(/[\\/]/u).at(-1) ?? change.path}${'diff' in change ? ` · ${t('file.manualEdit')}` : ''}`,
        icon: <LinkIcon kind={classifyLinkPath(change.path)} size={16} />,
        tooltip: change.path,
      }))}
    onClose={() => { setOpen(false) }}
    onSelect={(id) => {
      const change = changes[Number(id)]
      if (change !== undefined) {
        if ('diff' in change) setManualPreview(change)
        else onOpenChange(change)
      }
      setOpen(false)
    }}
  />
    <Modal open={manualPreview !== null} onClose={() => { setManualPreview(null) }}
      title={t('file.changes')} closeLabel={t('cancel')}
      {...(manualPreview === null ? {} : { description: `${t('file.manualEdit')} · ${new Date(manualPreview.time).toLocaleString()}` })}>
      {manualPreview !== null && (manualPreview.diff === null
        ? <p>{t('file.diffTooLarge')}</p>
        : <DiffBlock key={manualPreview.id} diffs={[{ path: manualPreview.path, ...manualPreview.diff }]} labels={{
          copy: t('copy'), copied: t('copied'), collapse: t('code.collapse'),
          expand: count => t('file.diffMore', { count }), files: count => t('file.diffFiles', { count }),
        }} />)}
    </Modal>
  </>
}
