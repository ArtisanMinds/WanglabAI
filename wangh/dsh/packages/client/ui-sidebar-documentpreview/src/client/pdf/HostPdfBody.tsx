/** Embedded workspace PDFs use the host's shared reader without another PDF engine. */
import { useEffect, useRef, useState, type ReactNode } from 'react'
import { randomUUID } from '@deepseek-ai/dsh-util-crypto'
import { LoadingIndicator } from '../LoadingIndicator.tsx'
import type { PdfBodyProps } from './pdf.tsx'
import css from './HostPdfBody.module.css'

/**
 * Hand borrowed PDF bytes to a same-origin reader and retain the visible page per tab.
 * @param props - authorized document bytes and tab-local viewing state.
 * @returns the host reader inside the document panel.
 */
export function HostPdfBody(props: PdfBodyProps): ReactNode {
  const { tab } = props.useTabInfo()
  const view = props.useStore(state => state.byTab[tab.id])
  const frame = useRef<HTMLIFrameElement>(null)
  const [channel] = useState(() => randomUUID())
  const [ready, setReady] = useState(0)
  const { retainTab, actions } = props
  const data = props.content.kind === 'bytes' ? props.content.data : undefined
  const initialPage = useRef(view?.page ?? 1)
  const documentId = props.resourceAddress
  useEffect(() => { retainTab(tab.id, tab.signal) }, [retainTab, tab.id, tab.signal])
  useEffect(() => {
    const receive = (event: MessageEvent): void => {
      if (event.origin !== window.location.origin || event.source !== frame.current?.contentWindow
        || event.data?.channel !== channel) return
      if (event.data.type === 'wangh:pdf:ready') setReady(value => value + 1)
      if (event.data.type === 'wangh:pdf:page' && event.data.documentId === documentId
        && Number.isInteger(event.data.page) && event.data.page > 0 && !tab.signal.aborted) {
        initialPage.current = event.data.page
        actions.page(tab.id, event.data.page)
      }
    }
    window.addEventListener('message', receive)
    return () => window.removeEventListener('message', receive)
  }, [actions, channel, documentId, tab.id, tab.signal])
  useEffect(() => {
    if (!ready || !data || tab.signal.aborted) return
    frame.current?.contentWindow?.postMessage({
      type: 'wangh:pdf:open', channel, documentId, data, page: initialPage.current,
    }, window.location.origin)
  }, [channel, data, documentId, ready, tab.signal])
  return <>
    {!ready && <LoadingIndicator label={props.t('loading')} />}
    <iframe ref={frame} className={css.frame} data-pdf-preview hidden={!ready}
      src={`/pdf-reader?channel=${channel}`} title={props.t('title')} />
  </>
}
