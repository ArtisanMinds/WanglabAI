/** WangH product mark and wordmark for the embedded DSH shell. */

import { useEffect, useState } from 'react'
import clsx from 'clsx'
import type { IconProps } from './icons/props.ts'
import css from './BrandWordmark.module.css'

interface WangHWindow extends Window {
  __DSH_EMBEDDED__?: unknown
  __DSH_SESSION_ID__?: unknown
  __DSH_MODEL_ICON_URL__?: unknown
  __DSH_MODEL_ICON_URLS__?: unknown
  __DSH_MODEL_ICON_BY_ID__?: unknown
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

/** Read WangH's authenticated model avatar only inside a scoped embed. */
function modelIdentityKey(provider: string, model: string): string {
  return JSON.stringify([provider, model])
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

function safeModelIconUrl(raw: unknown): string | undefined {
  if (typeof raw !== 'string' || raw.trim() === '') return undefined
  try {
    const url = new URL(raw, window.location.href)
    if (url.origin !== window.location.origin) return undefined
    if (url.pathname !== '/api/v1/models/model/profile/image') return undefined
    return url.href
  } catch {
    return undefined
  }
}

function scopedModelIconUrl(identity?: ModelIdentity): string | undefined {
  if (typeof window === 'undefined') return undefined
  const dshWindow = window as WangHWindow
  if (dshWindow.__DSH_EMBEDDED__ !== true) return undefined
  if (typeof dshWindow.__DSH_SESSION_ID__ !== 'string'
    || dshWindow.__DSH_SESSION_ID__.trim() === '') return undefined
  if (identity !== undefined && typeof dshWindow.__DSH_MODEL_ICON_URLS__ === 'object'
    && dshWindow.__DSH_MODEL_ICON_URLS__ !== null) {
    const raw = (dshWindow.__DSH_MODEL_ICON_URLS__ as Record<string, unknown>)[
      modelIdentityKey(identity.provider, identity.model)
    ]
    const exact = safeModelIconUrl(raw)
    if (exact !== undefined) return exact
    // Some adapters report their native provider alias in message provenance
    // while the selector uses WangH's managed route. A unique model-id map is
    // still exact enough to recover that output avatar; ambiguous ids stay on
    // the provider-letter fallback rather than borrowing the current model.
    if (typeof dshWindow.__DSH_MODEL_ICON_BY_ID__ === 'object'
      && dshWindow.__DSH_MODEL_ICON_BY_ID__ !== null) {
      const byId = (dshWindow.__DSH_MODEL_ICON_BY_ID__ as Record<string, unknown>)[identity.model]
      const recovered = safeModelIconUrl(byId)
      if (recovered !== undefined) return recovered
    }
    return undefined
  }
  if (identity !== undefined) return undefined
  return safeModelIconUrl(dshWindow.__DSH_MODEL_ICON_URL__)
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
    window.addEventListener('wangh:model-icon', refresh)
    return () => { window.removeEventListener('wangh:model-icon', refresh) }
  }, [provider, model])
  // Reset load/error state if an embedded host changes sessions without replacing the tree.
  const fallbackIdentity = requested ?? currentModelIdentity()
  const fallback = fallbackIdentity?.provider.trim().charAt(0).toUpperCase() || 'W'
  return (
    <MarkImage
      key={iconUrl ?? `fallback:${fallback}`}
      iconUrl={iconUrl}
      size={size}
      className={className}
      alt={alt}
      fallback={fallback}
      identity={fallbackIdentity}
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
