import { useEffect, useId, useRef, useState } from 'react'
import { Button, Input } from '@deepseek-ai/dsh-client-ui-primitives'
import type { TranslateNS } from '@deepseek-ai/dsh-client-ui-slots'
import type { CompareWorkspaceFiles, FileComparison } from './file-comparison.ts'
import css from './FileReview.module.css'

/** Compare two authorized workspace files; closing or changing inputs cancels the request. */
export function FileComparisonPanel({ compareFiles, files, currentPath, t }: {
  compareFiles: CompareWorkspaceFiles
  files: readonly string[]
  currentPath?: string | undefined
  t: TranslateNS<'sidebarFiles'>
}) {
  const [original, setOriginal] = useState(currentPath ?? '')
  const [revised, setRevised] = useState('')
  const [ignoreWhitespace, setIgnoreWhitespace] = useState(false)
  const [result, setResult] = useState<FileComparison | null>(null)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const request = useRef<AbortController | null>(null)
  const optionsId = useId()
  const cancel = (): void => { request.current?.abort(); request.current = null; setBusy(false) }
  useEffect(() => () => { request.current?.abort() }, [])
  const changed = (): void => { cancel(); setResult(null); setError(null) }
  const compare = async (): Promise<void> => {
    cancel()
    const controller = new AbortController()
    request.current = controller
    setBusy(true); setError(null); setResult(null)
    try {
      const next = await compareFiles(original.trim(), revised.trim(), ignoreWhitespace, controller.signal)
      if (!controller.signal.aborted) setResult(next)
    } catch (reason) {
      if (!controller.signal.aborted) setError(reason instanceof Error ? reason.message : t('file.compareFailed'))
    } finally {
      if (request.current === controller) { request.current = null; setBusy(false) }
    }
  }
  let remaining = 5000
  const hunks = result?.hunks.map(hunk => {
    const lines = hunk.lines.slice(0, Math.max(0, remaining))
    remaining -= hunk.lines.length
    return { ...hunk, lines }
  }).filter(hunk => hunk.lines.length > 0) ?? []
  return <div className={css.comparison}>
    <form className={css.compareForm} onSubmit={event => { event.preventDefault(); void compare() }}>
      <label>{t('file.original')}<Input list={optionsId} value={original} onChange={event => {
        changed(); setOriginal(event.target.value)
      }} /></label>
      <label>{t('file.revised')}<Input list={optionsId} value={revised} onChange={event => {
        changed(); setRevised(event.target.value)
      }} /></label>
      <datalist id={optionsId}>{files.map(path => <option key={path} value={path} />)}</datalist>
      <label className={css.whitespace}><input type="checkbox" checked={ignoreWhitespace} onChange={event => {
        changed(); setIgnoreWhitespace(event.target.checked)
      }} />{t('file.ignoreWhitespace')}</label>
      {busy
        ? <Button type="button" variant="outline" onClick={(event) => { event.preventDefault(); cancel() }}>{t('file.cancel')}</Button>
        : <Button type="submit" variant="primary" disabled={!original.trim() || !revised.trim() || original.trim() === revised.trim()}>{t('file.compare')}</Button>}
    </form>
    {busy && <p role="status">{t('file.comparing')}</p>}
    {error !== null && <p className={css.error} role="alert">{error}</p>}
    {result !== null && <>
      <div className={css.resultSummary}>{result.original.name} → {result.revised.name}
        <span>+{result.additions} −{result.deletions}</span></div>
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
