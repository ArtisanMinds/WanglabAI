/** Full Office editing inside the existing document tab and its abort lifetime. */
import { useEffect, useRef, useState, type ReactNode } from 'react'
import type { PropsLocale } from '@deepseek-ai/dsh-client-ui-slots'
import { Button } from '@deepseek-ai/dsh-client-ui-primitives'
import type { DocumentPreviewProps } from '../document/contract.ts'
import { hostFileOf } from '../rpc.ts'
import { LoadingIndicator } from '../LoadingIndicator.tsx'
import { OfficeEditorError, type MountOfficeEditor } from './onlyoffice.ts'
import common from '../TextPreview.module.css'
import css from './OfficeBody.module.css'

/** Document owner and the session-bound standard editor mount callback. */
export type OnlyOfficeBodyProps = DocumentPreviewProps & PropsLocale<'sidebarOffice'> & {
  readonly mountOfficeEditor: MountOfficeEditor
}

/** @param props - original workspace document and signed editor integration. @returns one editor or its localized load failure. */
export function OnlyOfficeBody(props: OnlyOfficeBodyProps): ReactNode {
  const { tab } = props.useTabInfo()
  const element = useRef<HTMLDivElement>(null)
  const [state, setState] = useState<'loading' | 'ready' | 'failed'>('loading')
  const [failure, setFailure] = useState('')
  const [notice, setNotice] = useState<string>()
  const request = props.content.kind === 'renderer' ? props.content : undefined
  const { resourceAddress, mountOfficeEditor, t } = props
  const revision = request?.revision
  useEffect(() => {
    if (request === undefined || element.current === null || tab.signal.aborted) return
    const controller = new AbortController()
    const signal = AbortSignal.any([controller.signal, tab.signal])
    let opened = false
    setState('loading')
    setNotice(undefined)
    const failed = (message: string): void => {
      if (signal.aborted) return
      if (opened) { setNotice(message); return }
      setFailure(message)
      setState('failed')
      request.failed()
    }
    void mountOfficeEditor(element.current, hostFileOf(resourceAddress), signal, {
      ready: (version) => {
        if (signal.aborted) return
        opened = true
        setState('ready')
        request.loaded(version)
      },
      saved: (version) => { if (!signal.aborted) request.loaded(version) },
      notice: (message) => { if (!signal.aborted) setNotice(message) },
      failed,
    }).catch((error: unknown) => { failed(error instanceof OfficeEditorError ? error.message : t('editorFailed')) })
    return () => { controller.abort() }
  }, [mountOfficeEditor, resourceAddress, revision, tab.signal])
  return <div className={css.editor} data-office-editor data-office-editor-state={state}>
    {notice !== undefined && <p className={css.editorNotice} role="alert">
      <span>{notice}</span>
      <Button size="sm" onClick={request?.reload}>{t('editorReopen')}</Button>
    </p>}
    <div ref={element} className={css.editorHost} />
    {state === 'loading' && <div className={css.editorStatus}><LoadingIndicator label={t('editorLoading')} /></div>}
    {state === 'failed' && <div className={css.editorStatus} role="alert">
      <div className={common.empty}>
        <p className={common.emptyLine}>{failure}</p>
        <Button size="sm" onClick={request?.reload}>{t('retry')}</Button>
      </div>
    </div>}
  </div>
}
