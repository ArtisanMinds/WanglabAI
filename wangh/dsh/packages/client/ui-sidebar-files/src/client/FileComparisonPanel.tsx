import { useEffect, useId, useRef, useState } from 'react'
import { Button, Menu, PathLabel, Tooltip, IconChevronDownOutlineRegular } from '@deepseek-ai/dsh-client-ui-primitives/client'
import { pathPartsOf } from '@deepseek-ai/dsh-util-workspace-path'
import type { TranslateNS } from '@deepseek-ai/dsh-client-ui-slots/client'
import type { CompareWorkspaceFiles, FileComparison } from './file-comparison.ts'
import type { FileChoice } from './file-change-paths.ts'
import css from './FileReview.module.css'

/** Let the prefix ellipsize to its available width while the filename suffix stays visible. */
function pathLabel(path: string) {
  const chars = Array.from(path)
  const name = pathPartsOf(path).name
  const dot = name.lastIndexOf('.')
  const extensionLength = dot > 0 ? Array.from(name.slice(dot)).length : 0
  const tail = Math.max(8, extensionLength)
  return <span className={css.comparisonPath} aria-label={path}>
    <span className={css.pathPrefix} aria-hidden="true">{chars.slice(0, -tail).join('')}</span>
    <PathLabel path={chars.slice(-tail).join('')} className={css.pathSuffix} aria-hidden="true" />
  </span>
}

/**
 * Compare current-folder selections; changing a selection or leaving cancels its request.
 * @param props - authorized choices, comparison callback, initial selection, and localized copy.
 * @returns the comparison form and its result.
 */
export function FileComparisonPanel({ compareFiles, files, currentPath, t }: {
  compareFiles: CompareWorkspaceFiles
  files: readonly FileChoice[]
  currentPath?: string | undefined
  t: TranslateNS<'sidebarFiles'>
}) {
  const [original, setOriginal] = useState(files.find(file => file.path === currentPath)?.path ?? '')
  const [revised, setRevised] = useState('')
  const [ignoreWhitespace, setIgnoreWhitespace] = useState(false)
  const [result, setResult] = useState<FileComparison | null>(null)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [picker, setPicker] = useState<'original' | 'revised' | null>(null)
  const request = useRef<AbortController | null>(null)
  const fieldId = useId()
  const originalFile = files.find(file => file.path === original)
  const revisedFile = files.find(file => file.path === revised)
  const cancel = (): void => { request.current?.abort(); request.current = null; setBusy(false) }
  useEffect(() => () => { request.current?.abort() }, [])
  const changed = (): void => { cancel(); setResult(null); setError(null) }
  const compare = async (): Promise<void> => {
    if (busy || originalFile === undefined || revisedFile === undefined || original === revised) return
    cancel()
    const controller = new AbortController()
    request.current = controller
    setBusy(true); setError(null); setResult(null)
    try {
      const next = await compareFiles(originalFile.path, revisedFile.path, ignoreWhitespace, controller.signal)
      if (!controller.signal.aborted) setResult(next)
    } catch (reason) {
      if (!controller.signal.aborted) setError(reason instanceof Error ? reason.message : t('file.compareFailed'))
    } finally {
      if (request.current === controller) { request.current = null; setBusy(false) }
    }
  }
  let remaining = 5000
  const hunks = result?.hunks.map((hunk) => {
    const lines = hunk.lines.slice(0, Math.max(0, remaining))
    remaining -= hunk.lines.length
    return { ...hunk, lines }
  }).filter(hunk => hunk.lines.length > 0) ?? []
  return <div className={css.comparison}>
    <form className={css.compareForm} onSubmit={(event) => { event.preventDefault(); void compare() }}>
      {(['original', 'revised'] as const).map((field) => {
        const selected = field === 'original' ? originalFile : revisedFile
        return <div className={css.fileField} key={field}>
          <span id={`${fieldId}-${field}`}>{t(field === 'original' ? 'file.original' : 'file.revised')}</span>
          <Menu portal autoFocus listClassName={css.fileMenu} open={picker === field} onClose={() => { setPicker(null) }}
            selectedId={selected?.path}
            items={files.length === 0 ? [{ id: 'empty', label: t('file.noComparisonFiles'), disabled: true }]
              : files.map(file => ({ id: file.path, hint: file.label,
                label: pathLabel(file.label) }))}
            onSelect={(path) => {
              changed()
              if (field === 'original') setOriginal(path)
              else setRevised(path)
              setPicker(null)
            }}
            anchor={<Tooltip label={selected?.label ?? ''} disabled={selected === undefined} portal side="top">
              <Button variant="outline" className={css.filePicker}
                data-file-comparison-picker={field} aria-labelledby={`${fieldId}-${field} ${fieldId}-${field}-value`}
                aria-haspopup="menu" aria-expanded={picker === field}
                onClick={() => { setPicker(value => value === field ? null : field) }}>
                <span id={`${fieldId}-${field}-value`} aria-label={selected?.label}>
                  {selected === undefined ? t('file.chooseFile') : pathLabel(selected.label)}
                </span>
                <IconChevronDownOutlineRegular />
              </Button></Tooltip>} />
        </div>
      })}
      <label className={css.whitespace}><input type="checkbox" checked={ignoreWhitespace} onChange={(event) => {
        changed(); setIgnoreWhitespace(event.target.checked)
      }} />{t('file.ignoreWhitespace')}</label>
      {busy
        ? <Button type="button" variant="outline" onClick={(event) => { event.preventDefault(); cancel() }}>{t('file.cancel')}</Button>
        : <Button type="submit" variant="primary" disabled={originalFile === undefined || revisedFile === undefined || original === revised}>{t('file.compare')}</Button>}
    </form>
    {busy && <p role="status">{t('file.comparing')}</p>}
    {error !== null && <p className={css.error} role="alert">{error}</p>}
    {result !== null && <>
      <div className={css.resultSummary}>
        <Tooltip label={`${originalFile?.label ?? ''} → ${revisedFile?.label ?? ''}`} portal side="top">
          <span className={css.resultPaths} role="group" tabIndex={0} aria-label={`${originalFile?.label ?? ''} → ${revisedFile?.label ?? ''}`}>
            {pathLabel(originalFile?.label ?? '')} → {pathLabel(revisedFile?.label ?? '')}
          </span>
        </Tooltip>
        <span className={css.resultCounts}>+{result.additions} −{result.deletions}</span></div>
      {(result.original.notices.length > 0 || result.revised.notices.length > 0) && <p className={css.notice}>{t('file.compareTextOnly')}</p>}
      {hunks.length === 0 && <p>{t('file.compareIdentical')}</p>}
      <div className={css.diff} tabIndex={0} aria-label={t('file.compare')}>
        {hunks.map((hunk, index) => <div key={index}>
          <div className={css.hunk}>{hunk.header}</div>
          {hunk.lines.map((line, row) => <div key={row} className={css.line} data-kind={line.type}>
            <span className={css.lineNumber}>{line.oldNumber ?? ''}</span>
            <span className={css.lineNumber}>{line.newNumber ?? ''}</span>
            <code>{line.type === 'added' ? '+' : line.type === 'removed' ? '−' : ' '} {line.content}</code>
          </div>)}
        </div>)}
      </div>
      {remaining < 0 && <p className={css.notice}>{t('file.compareDisplayLimit')}</p>}
    </>}
  </div>
}
