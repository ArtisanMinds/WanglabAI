import { useState } from 'react'
import { IconBranchOutline16, LinkIcon, classifyLinkPath, Menu, Tooltip } from '@deepseek-ai/dsh-client-ui-primitives'
import type { TranslateNS } from '@deepseek-ai/dsh-client-ui-slots'
import type { WorkspaceFileChange } from '../contract/slots.ts'
import css from './WorkspaceFilePanel.module.css'

/** Open the existing tool details for a file change, without another diff renderer. */
export function FileChangesMenu({ listChanges, onOpenChange, t }: {
  listChanges: () => WorkspaceFileChange[]
  onOpenChange: (change: WorkspaceFileChange) => void
  t: TranslateNS<'conversation'>
}) {
  const [open, setOpen] = useState(false)
  const [changes, setChanges] = useState<WorkspaceFileChange[]>([])
  return <Menu
    open={open}
    portal
    compact
    align="end"
    anchor={<Tooltip label={t('file.changes')} side="bottom">
      <button type="button" className={css.iconButton} aria-label={t('file.changes')}
        aria-expanded={open} onClick={() => {
          if (!open) setChanges(listChanges())
          setOpen(!open)
        }}><IconBranchOutline16 /></button>
    </Tooltip>}
    items={changes.length === 0
      ? [{ type: 'label', id: 'empty', text: t('file.noChanges') }]
      : changes.map((change, index) => ({
        id: String(index),
        label: change.path.split(/[\\/]/u).at(-1) ?? change.path,
        icon: <LinkIcon kind={classifyLinkPath(change.path)} size={16} />,
        tooltip: change.path,
      }))}
    onClose={() => { setOpen(false) }}
    onSelect={(id) => {
      const change = changes[Number(id)]
      if (change !== undefined) onOpenChange(change)
      setOpen(false)
    }}
  />
}
