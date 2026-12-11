/** File changes share the Files pane, diff primitive, and comparison panel. */
import { useMemo, useState } from 'react'
import type { ReactNode } from 'react'
import { Button, DiffBlock, FileTypeIcon, PathLabel, classifyFileType } from '@deepseek-ai/dsh-client-ui-primitives/client'
import { pathPartsOf, resolveWorkspacePath } from '@deepseek-ai/dsh-util-workspace-path'
import type { TranslateNS, InjectFace } from '@deepseek-ai/dsh-client-ui-slots/client'
import type { createFileChangesSource } from './file-changes-source.ts'
import type { CompareWorkspaceFiles } from './file-comparison.ts'
import type { FilesTreeState } from './store.ts'
import { fileChangePaths, normalizedChangePath } from './file-change-paths.ts'
import type { WorkspaceLabel } from './workspace-labels.ts'
import { FileComparisonPanel } from './FileComparisonPanel.tsx'
import css from './FileReview.module.css'

/** Framework-bound source consumed only while the changes view is open. */
export type FileChangesInjected = InjectFace<{ hooks: { fileChanges: ReturnType<typeof createFileChangesSource> } }>

/**
 * Render change history and comparisons inside the existing Files tab.
 * @param props - framework-bound records, tree labels, file operations, and navigation.
 * @returns the Files pane's change-history or comparison view.
 */
export function FileChangesMenu({ useFileChanges, compareFiles, state, embedded, workspace, openFile, back, t }: FileChangesInjected & {
  compareFiles: CompareWorkspaceFiles
  state: FilesTreeState
  embedded?: boolean
  workspace?: WorkspaceLabel | undefined
  openFile: (path: string) => void
  back: () => void
  t: TranslateNS<'sidebarFiles'>
}): ReactNode {
  const changes = useFileChanges(value => value)
  const [tab, setTab] = useState<'changes' | 'compare'>('changes')
  const [selected, setSelected] = useState<string>()
  const paths = useMemo(() => fileChangePaths(state, t('file.sharedDirectory'), {
    embedded: embedded === true, workspace, rootLabel: embedded === true ? workspace?.label ?? t('workspace.default') : '',
  }), [state.root, state.levels, embedded, workspace, t])
  const { labelFor } = paths
  const grouped = useMemo(() => {
    const groups = new Map<string, typeof changes>()
    for (const change of changes) {
      const path = normalizedChangePath(state.root, change.path)
      const group = groups.get(path) ?? []
      group.push(change)
      groups.set(path, group)
    }
    return groups
  }, [changes, state.root])
  const path = selected !== undefined && grouped.has(selected) ? selected : grouped.keys().next().value
  const currentPath = path === undefined ? undefined : grouped.get(path)?.[0]?.path
  return <section className={css.content} aria-label={t('file.changes')} data-files-view="changes">
    <div className={css.navigation}>
      <div className={css.tabs} role="tablist" aria-label={t('file.changes')}>
        <button type="button" role="tab" aria-selected={tab === 'changes'} onClick={() => { setTab('changes') }}>{t('file.changeHistory')}</button>
        <button type="button" role="tab" aria-selected={tab === 'compare'} onClick={() => { setTab('compare') }}>{t('file.compare')}</button>
      </div>
      <Button size="sm" variant="ghost" onClick={back}>{t('file.backToFiles')}</Button>
    </div>
    {tab === 'compare' ? <FileComparisonPanel compareFiles={compareFiles} files={paths.choices(currentPath)} currentPath={currentPath} t={t} />
      : changes.length === 0 ? <p className={css.notice}>{t('file.noChanges')}</p> : <div className={css.review}>
        <nav className={css.files} aria-label={t('file.changedFiles')}>{[...grouped.keys()].map((value) => {
          const label = labelFor(value)
          const parts = pathPartsOf(label)
          return <button type="button" key={value} aria-pressed={value === path} aria-label={label}
            onClick={() => { setSelected(value) }}><FileTypeIcon kind={classifyFileType(value)} size={16} />
            <span className={css.fileLabel}><PathLabel path={parts.name} />
              {parts.directory !== '' && <span className={css.directory}>{parts.directory.replace(/\/$/u, '')}</span>}</span></button>
        })}</nav>
        <div className={css.changes}>{(path === undefined ? [] : grouped.get(path) ?? []).map(change => <section
          key={change.id} className={css.change}>
          <header><time dateTime={new Date(change.time).toISOString()}>{new Date(change.time).toLocaleString()}</time>
            {change.source !== undefined && <span>{t(change.source === 'manual' ? 'file.manualEdit' : 'file.modelEdit')}</span>}
            <Button size="sm" variant="ghost" onClick={() => { openFile(resolveWorkspacePath(state.root, change.path)) }}>
              {t('file.openChanged')}</Button></header>
          {change.diffs === undefined ? <p className={css.notice}>{t(change.previewOmission === 'size-limit' ? 'file.diffTooLarge'
            : change.previewOmission === 'comparison-limit' ? 'file.diffComparisonLimit' : 'file.diffUnavailable')}</p>
            : <DiffBlock diffs={change.diffs.map(diff => ({ ...diff, path: labelFor(diff.path) }))} labels={{
              copy: t('file.copy'), copied: t('file.copied'), codeLabel: t('file.code'), wrapLabel: t('file.wrap'), unwrapLabel: t('file.unwrap'),
              collapse: t('file.collapse'), expand: hidden => t('file.moreLines', { hidden }), collapseAria: t('file.collapse'), expandAria: hidden => t('file.moreLines', { hidden }),
            }} />}
        </section>)}</div>
      </div>}
  </section>
}
