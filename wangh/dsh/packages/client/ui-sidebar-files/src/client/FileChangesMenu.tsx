/** File-review controls reuse the existing modal, diff primitive and comparison panel. */
import { useState } from 'react'
import { Button, DiffBlock, FileTypeIcon, IconDiffOutlineRegular, Modal, Tooltip, classifyFileType } from '@deepseek-ai/dsh-client-ui-primitives'
import type { WorkspaceEdit } from '@deepseek-ai/dsh-client-ui-primitives'
import type { TranslateNS } from '@deepseek-ai/dsh-client-ui-slots'
import type { CompareWorkspaceFiles } from './file-comparison.ts'
import { FileComparisonPanel } from './FileComparisonPanel.tsx'
import css from './FileReview.module.css'
import filesCss from './FilesBody.module.css'

/** Scan only the loaded journal when opened; file reads and comparisons remain user initiated. */
export function FileChangesMenu({ listChanges, compareFiles, files, openFile, t }: {
  listChanges: () => WorkspaceEdit[]; compareFiles: CompareWorkspaceFiles; files: readonly string[];
  openFile: (path: string) => void; t: TranslateNS<'sidebarFiles'>
}) {
  const [open, setOpen] = useState(false), [tab, setTab] = useState<'changes' | 'compare'>('changes')
  const [changes, setChanges] = useState<WorkspaceEdit[]>([]), [selected, setSelected] = useState<string>()
  const paths = [...new Set(changes.map(change => change.path))]
  const path = selected !== undefined && paths.includes(selected) ? selected : paths[0]
  return <>
    <Tooltip label={t('file.changes')} side="bottom"><button type="button" className={filesCss.tool}
      aria-label={t('file.changes')} aria-haspopup="dialog" aria-expanded={open}
      onClick={() => { setChanges(listChanges()); setOpen(true) }}><IconDiffOutlineRegular /></button></Tooltip>
    <Modal open={open} onClose={() => { setOpen(false) }} title={t('file.changes')} closeLabel={t('file.cancel')}
      className={css.modal ?? ''} contentClassName={css.content ?? ''}>
      <div className={css.tabs} role="tablist" aria-label={t('file.changes')}>
        <button type="button" role="tab" aria-selected={tab === 'changes'} onClick={() => { setTab('changes') }}>{t('file.changeHistory')}</button>
        <button type="button" role="tab" aria-selected={tab === 'compare'} onClick={() => { setTab('compare') }}>{t('file.compare')}</button>
      </div>
      {open && (tab === 'compare' ? <FileComparisonPanel compareFiles={compareFiles} files={files} t={t} />
        : changes.length === 0 ? <p>{t('file.noChanges')}</p> : <div className={css.review}>
          <nav className={css.files} aria-label={t('file.changedFiles')}>{paths.map(value => <button type="button" key={value}
            aria-pressed={value === path} onClick={() => { setSelected(value) }}><FileTypeIcon kind={classifyFileType(value)} size={16} /><span>{value}</span></button>)}</nav>
          <div className={css.changes}>{changes.filter(change => change.path === path).map(change => <section key={change.id} className={css.change}>
            <header><time dateTime={new Date(change.time).toISOString()}>{new Date(change.time).toLocaleString()}</time>
              {change.source !== undefined && <span>{t(change.source === 'manual' ? 'file.manualEdit' : 'file.modelEdit')}</span>}
              <Button size="sm" variant="ghost" onClick={() => { openFile(change.path); setOpen(false) }}>{t('file.openChanged')}</Button></header>
            {change.diffs === undefined ? <p className={css.notice}>{t(change.previewOmission === 'size-limit' ? 'file.diffTooLarge'
              : change.previewOmission === 'comparison-limit' ? 'file.diffComparisonLimit' : 'file.diffUnavailable')}</p> : <DiffBlock diffs={change.diffs} labels={{
              copy: t('file.copy'), copied: t('file.copied'), codeLabel: t('file.code'), wrapLabel: t('file.wrap'), unwrapLabel: t('file.unwrap'),
              collapse: t('file.collapse'), expand: hidden => t('file.moreLines', { hidden }), collapseAria: t('file.collapse'), expandAria: hidden => t('file.moreLines', { hidden }),
            }} />}
          </section>)}</div>
        </div>)}
    </Modal>
  </>
}
