/** WangH product mark and wordmark for the embedded DSH shell. */

import { useEffect, useState } from 'react'
import clsx from 'clsx'
import type { IconProps } from './icons/props.ts'
import css from './BrandWordmark.module.css'

interface WangHWindow extends Window {
  __DSH_EMBEDDED__?: unknown
  __DSH_SESSION_ID__?: unknown
  __DSH_MODEL_IDENTITY__?: unknown
}

interface ModelIdentity {
  provider: string
  model: string
}

/** Display options for the WangH wordmark. */
export interface BrandWordmarkProps extends IconProps {
  /** Whether to include the leading WangH model mark; defaults to true. */
  includeMark?: boolean | undefined
}

function currentModelIdentity(): ModelIdentity | undefined {
  if (typeof window === 'undefined') return undefined
  const value = (window as WangHWindow).__DSH_MODEL_IDENTITY__
  if (typeof value !== 'object' || value === null) return undefined
  const { provider, model } = value as Partial<ModelIdentity>
  return typeof provider === 'string' && provider !== '' && typeof model === 'string' && model !== ''
    ? { provider, model }
    : undefined
}

function profileIconUrl(model: string): string | undefined {
  if (typeof window === 'undefined' || model.trim() === '') return undefined
  return `/api/v1/models/model/profile/image?id=${encodeURIComponent(model)}`
}

function scopedModelIconUrl(identity?: ModelIdentity): string | undefined {
  if (typeof window === 'undefined') return undefined
  const dshWindow = window as WangHWindow
  if (dshWindow.__DSH_EMBEDDED__ !== true) return undefined
  if (typeof dshWindow.__DSH_SESSION_ID__ !== 'string'
    || dshWindow.__DSH_SESSION_ID__.trim() === '') return undefined
  return profileIconUrl((identity ?? currentModelIdentity())?.model ?? '')
}

function MarkImage({ iconUrl, size, className, alt, fallback = 'W', identity }: {
  iconUrl: string | undefined
  size: number
  className?: string | undefined
  alt?: string | undefined
  fallback?: string | undefined
  identity?: ModelIdentity | undefined
}) {
  const [loaded, setLoaded] = useState(false)
  const [failed, setFailed] = useState(false)
  const state = iconUrl === undefined || failed ? 'fallback' : loaded ? 'loaded' : 'loading'

  return (
    <span
      className={clsx(css.mark, className)}
      style={{ width: size, height: size }}
      data-wangh-mark=""
      data-model-icon-state={state}
      data-model-provider={identity?.provider}
      data-model-id={identity?.model}
      aria-hidden={alt === undefined || !loaded ? true : undefined}
    >
      {state === 'fallback' && (
        <span className={css.fallback} style={{ fontSize: size * 0.54 }} aria-hidden="true">{fallback}</span>
      )}
      {iconUrl !== undefined && !failed && (
        <img
          className={clsx(css.modelIcon, loaded && css.modelIconLoaded)}
          src={iconUrl}
          alt={alt ?? ''}
          aria-hidden={alt === undefined ? true : undefined}
          decoding="async"
          referrerPolicy="no-referrer"
          onLoad={() => { setLoaded(true) }}
          onError={() => { setLoaded(false); setFailed(true) }}
        />
      )}
    </span>
  )
}

/** Fixed-geometry WangH mark with an authenticated model-avatar transition. */
export function WangHMark({ size = 24, className, alt, provider, model }: IconProps & {
  alt?: string | undefined
  /** Exact output provenance; omitted means the current composer model. */
  provider?: string | undefined
  /** Exact output provenance; omitted means the current composer model. */
  model?: string | undefined
}) {
  const requested = provider !== undefined && model !== undefined ? { provider, model } : undefined
  const [iconUrl, setIconUrl] = useState<string | undefined>(() => scopedModelIconUrl(requested))
  useEffect(() => {
    const refresh = (): void => { setIconUrl(scopedModelIconUrl(requested)) }
    refresh()
    window.addEventListener('wangh:model-metadata', refresh)
    return () => { window.removeEventListener('wangh:model-metadata', refresh) }
  }, [provider, model])
  const identity = requested ?? currentModelIdentity()
  return (
    <MarkImage
      key={iconUrl ?? 'fallback'}
      iconUrl={iconUrl}
      size={size}
      className={className}
      alt={alt}
      identity={identity}
    />
  )
}

/**
 * Render the WangH wordmark while retaining the upstream includeMark API.
 * The complete group is decorative when embedded in a labelled command.
 */
export function BrandWordmark({ size = 24, className, includeMark = true }: BrandWordmarkProps) {
  return (
    <span
      className={clsx(css.wordmark, className)}
      style={{ minHeight: size, lineHeight: `${size}px` }}
      aria-hidden="true"
      data-wangh-wordmark=""
    >
      {includeMark && <WangHMark size={size} />}
      <span className={css.name} style={{ fontSize: size * (16 / 24), lineHeight: `${size}px` }}>WangH</span>
    </span>
  )
}
