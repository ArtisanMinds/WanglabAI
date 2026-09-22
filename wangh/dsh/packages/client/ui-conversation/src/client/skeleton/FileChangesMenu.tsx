import { useEffect, useState } from 'react'
import { Button, DiffBlock, IconBranchOutline16, LinkIcon, classifyLinkPath, Modal, Tooltip } from '@deepseek-ai/dsh-client-ui-primitives'
import type { TranslateNS } from '@deepseek-ai/dsh-client-ui-slots'
import type { WorkspaceFileChange, WorkspaceManualFileChange } from '../contract/slots.ts'
import type { CompareWorkspaceFiles } from '../contract/file-comparison.ts'
import { FileComparisonPanel } from './FileComparisonPanel.tsx'
import css from './WorkspaceFilePanel.module.css'
import review from './FileReview.module.css'

const emptyManualChanges: readonly WorkspaceManualFileChange[] = []
const emptyFiles: readonly string[] = []

/** Review loaded tool edits and manual saves in one file-selectable, existing modal. */
export function FileChangesMenu({ listChanges, manualChanges = emptyManualChanges, onOpenChange,
  revision, compareFiles, files = emptyFiles, currentPath, scope, t }: {
  listChanges: () => WorkspaceFileChange[]
  manualChanges?: readonly WorkspaceManualFileChange[] | undefined
  onOpenChange: (change: WorkspaceFileChange) => void
  revision?: number | undefined
  compareFiles?: CompareWorkspaceFiles | undefined
  files?: readonly string[]
  currentPath?: string | undefined
  scope?: string | undefined
  t: TranslateNS<'conversation'>
}) {
  const [open, setOpen] = useState(false)
  const [changes, setChanges] = useState<(WorkspaceFileChange | WorkspaceManualFileChange)[]>([])
  const [selected, setSelected] = useState<string | null>(null)
  const [tab, setTab] = useState<'changes' | 'compare'>('changes')
  useEffect(() => {
    if (open) setChanges([...listChanges(), ...manualChanges].sort((left, right) => right.time - left.time))
  }, [open, revision, listChanges, manualChanges])
  useEffect(() => { setOpen(false); setSelected(null); setTab('changes') }, [scope])
  const paths = open ? [...new Set(changes.map(change => change.path))] : []
  const path = selected !== null && paths.includes(selected) ? selected : paths[0]
  const shown = open ? changes.filter(change => change.path === path) : []
  return <>
    <Tooltip label={t('file.changes')} side="bottom">
      <button type="button" className={css.iconButton} aria-label={t('file.changes')}
        aria-haspopup="dialog" aria-expanded={open} onClick={() => { setOpen(true) }}><IconBranchOutline16 /></button>
    </Tooltip>
    <Modal open={open} onClose={() => { setOpen(false) }} title={t('file.changes')} closeLabel={t('cancel')}
      className={review.modal ?? ''} contentClassName={review.content ?? ''}>
      {compareFiles !== undefined && <div className={review.tabs} role="tablist" aria-label={t('file.changes')}>
        <button type="button" role="tab" aria-selected={tab === 'changes'} onClick={() => { setTab('changes') }}>{t('file.changeHistory')}</button>
        <button type="button" role="tab" aria-selected={tab === 'compare'} onClick={() => { setTab('compare') }}>{t('file.compare')}</button>
      </div>}
      {open && tab === 'compare' && compareFiles !== undefined
        ? <FileComparisonPanel compareFiles={compareFiles} files={files} currentPath={currentPath} t={t} />
        : changes.length === 0 ? <p>{t('file.noChanges')}</p> : <div className={review.review}>
          <nav className={review.files} aria-label={t('file.changedFiles')}>
            {paths.map(value => <button type="button" key={value} aria-pressed={value === path} title={value}
              onClick={() => { setSelected(value) }}>
              <LinkIcon kind={classifyLinkPath(value)} size={16} /><span>{value.split(/[\\/]/u).at(-1) ?? value}</span>
            </button>)}
          </nav>
          <div className={review.changes}>
            {shown.map((change, index) => {
              const manual = 'diff' in change
              const diffs = manual ? change.diff === null ? null : [change.diff] : change.diffs
              return <section className={review.change} key={manual ? change.id : `${change.target.callId}:${index}`}>
                <header><time dateTime={new Date(change.time).toISOString()}>{new Date(change.time).toLocaleString()}</time>
                  <span>{t(manual ? 'file.manualEdit' : 'file.modelEdit')}</span></header>
                {diffs === null ? <p>{t('file.diffTooLarge')}</p> : diffs !== undefined && <DiffBlock
                  diffs={diffs.map(diff => ({ path: change.path, ...diff }))} labels={{
                    copy: t('copy'), copied: t('copied'), collapse: t('code.collapse'),
                    expand: count => t('file.diffMore', { count }), files: count => t('file.diffFiles', { count }),
                  }} />}
                {!manual && <Button variant="ghost" size="sm" onClick={() => { setOpen(false); onOpenChange(change) }}>{t('file.viewOperation')}</Button>}
              </section>
            })}
          </div>
        </div>}
    </Modal>
  </>
}
