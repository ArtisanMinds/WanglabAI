/** Native streaming video with revision-owned preparation and media cleanup. */
import { useEffect, useRef, useState, type ReactNode } from 'react'
import type { PropsLocale } from '@deepseek-ai/dsh-client-ui-slots/client'
import { Button, FileTypeIcon, classifyFileType } from '@deepseek-ai/dsh-client-ui-primitives/client'
import { pathPartsOf } from '@deepseek-ai/dsh-util-workspace-path'
import type { DocumentPreviewProps } from '../document/contract.ts'
import { hostFileOf } from '../rpc.ts'
import { LoadingIndicator } from '../LoadingIndicator.tsx'
import type { LoadVideoSource, VideoFailure, VideoSource } from './source.ts'
import common from '../TextPreview.module.css'
import css from './VideoBody.module.css'

/** Video preparation callback supplied by the registration's services. */
export interface VideoInjected {
  /** Authorize metadata and check the media endpoint without fetching video bytes. */
  readonly loadSource: LoadVideoSource
}

/** Shared document inputs plus video-specific preparation and copy. */
export type VideoBodyProps = DocumentPreviewProps & VideoInjected & PropsLocale<'sidebarVideo'>

type View = { readonly revision: number; readonly address: string; readonly signal: AbortSignal; readonly source: VideoSource }

/**
 * Present one video revision and release media requests when its tab is hidden or closed.
 * @param props - document owner, tab lifetime, source preparation, and localized labels.
 * @returns loading status, native playback controls, or an actionable failure.
 */
export function VideoBody(props: VideoBodyProps): ReactNode {
  const { tab } = props.useTabInfo()
  const { resourceAddress, loadSource, t } = props
  const request = props.content.kind === 'renderer' ? props.content : undefined
  const revision = request?.revision
  const [view, setView] = useState<View>()
  useEffect(() => {
    if (request === undefined || !tab.visible || tab.signal.aborted) return
    const controller = new AbortController()
    const signal = AbortSignal.any([controller.signal, tab.signal])
    setView(undefined)
    void loadSource(hostFileOf(resourceAddress), signal).then((source) => {
      if (signal.aborted) return
      setView({ revision: request.revision, address: resourceAddress, signal, source })
      if ('failure' in source) request.failed()
    }, () => {
      if (signal.aborted) return
      setView({ revision: request.revision, address: resourceAddress, signal, source: { failure: 'network' } })
      request.failed()
    })
    return () => { controller.abort() }
  }, [revision, resourceAddress, tab.id, tab.signal, tab.visible, loadSource])
  if (request === undefined || !tab.visible) return null
  const current = view !== undefined && view.revision === revision && view.address === resourceAddress && !view.signal.aborted
  const source = current ? view.source : undefined
  const { name } = pathPartsOf(resourceAddress)
  if (source !== undefined && 'failure' in source) return <div className={common.empty} data-video-failed={source.failure}>
    <FileTypeIcon kind={classifyFileType(name)} size={36} />
    <p className={common.emptyLine}>{t(source.failure)}</p>
    <Button size="sm" onClick={request.reload}>{t('retry')}</Button>
  </div>
  if (source === undefined) return <LoadingIndicator label={t('loading')} />
  return <VideoPlayer key={`${resourceAddress}:${revision}`} source={source} signal={tab.signal}
    label={t('preview', { name })} loading={t('loading')} loaded={() => { request.loaded(source.version) }}
    failed={(failure) => {
      if (tab.signal.aborted) return
      setView(current => current === undefined ? current : { ...current, source: { failure } })
      request.failed()
    }} />
}

function VideoPlayer({ source, signal, label, loading, loaded, failed }: {
  readonly source: Extract<VideoSource, { url: string }>
  readonly signal: AbortSignal
  readonly label: string
  readonly loading: string
  readonly loaded: () => void
  readonly failed: (failure: VideoFailure) => void
}): ReactNode {
  const ref = useRef<HTMLVideoElement>(null)
  const [ready, setReady] = useState(false)
  useEffect(() => {
    const video = ref.current
    if (video === null || signal.aborted) return
    const release = () => {
      video.pause()
      video.removeAttribute('src')
      video.load()
    }
    video.src = source.url
    signal.addEventListener('abort', release, { once: true })
    return () => { signal.removeEventListener('abort', release); release() }
  }, [source.url, signal])
  return <div className={css.body} data-video-preview>
    {!ready && <div className={css.loading}><LoadingIndicator label={loading} /></div>}
    <video ref={ref} className={css.video} controls playsInline preload="metadata" aria-label={label}
      onLoadedMetadata={() => { if (!signal.aborted) { setReady(true); loaded() } }}
      onError={(event) => {
        if (signal.aborted) return
        const code = event.currentTarget.error?.code
        if (code === 1) return
        failed(code === 3 ? 'decode' : code === 4 ? 'unsupported' : 'network')
      }} />
  </div>
}
