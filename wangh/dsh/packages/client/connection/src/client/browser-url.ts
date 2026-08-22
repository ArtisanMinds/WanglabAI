/** Same-origin transport URL mapping for an embedded DSH web surface. */

const INTERNAL_BASE = 'http://dsh.internal'

interface BrowserGlobals {
  /** Optional path owned by an authenticated embedding reverse proxy. */
  __DSH_BASE_PATH__?: unknown
  /** Optional chat-neutral path for immutable browser assets and plugins. */
  __DSH_STATIC_BASE_PATH__?: unknown
  location?: { origin?: unknown }
}

/** Return a normalized proxy base or no mapping for an invalid host value. */
function configuredBasePath(): string | undefined {
  const value = (globalThis as unknown as BrowserGlobals).__DSH_BASE_PATH__
  if (typeof value !== 'string') return undefined
  const normalized = value.trim().replace(/\/+$/, '')
  if (normalized === '' || normalized === '/') return undefined
  if (!normalized.startsWith('/') || normalized.startsWith('//')) return undefined
  if (normalized.includes('?') || normalized.includes('#')) return undefined
  if (normalized.split('/').some(segment => segment === '.' || segment === '..')) return undefined
  return normalized
}

/** Return the optional chat-neutral static prefix emitted by WangH. */
function configuredStaticBasePath(): string | undefined {
  const value = (globalThis as unknown as BrowserGlobals).__DSH_STATIC_BASE_PATH__
  if (typeof value !== 'string') return undefined
  const normalized = value.trim().replace(/\/+$/, '')
  if (normalized === '' || normalized === '/') return undefined
  if (!normalized.startsWith('/') || normalized.startsWith('//')) return undefined
  if (normalized.includes('?') || normalized.includes('#')) return undefined
  if (normalized.split('/').some(segment => segment === '.' || segment === '..')) return undefined
  return normalized
}

/**
 * Browser origin, with the in-process authority retained outside a browser.
 * @returns the browser origin or the in-process transport authority.
 */
export function browserTransportBase(): string {
  const origin = (globalThis as unknown as BrowserGlobals).location?.origin
  return typeof origin === 'string' && origin !== 'null' ? origin : INTERNAL_BASE
}

/**
 * Map DSH's canonical `/api` namespace below an embedding proxy path.
 *
 * DSH keeps `/api` as its protocol-level channel. The mapping is a browser
 * transport concern only, so host/in-process clients and every RPC envelope
 * remain unchanged.
 * @param input - absolute or base-relative DSH transport URL.
 * @returns a URL mapped through the embedding proxy when required.
 */
export function browserTransportUrl(input: string | URL): URL {
  const base = browserTransportBase()
  const url = input instanceof URL ? new URL(input.href) : new URL(input, base)
  if (url.origin !== new URL(base).origin) return url
  const staticPrefix = configuredStaticBasePath()
  if (
    staticPrefix !== undefined
    && (url.pathname === '/assets' || url.pathname.startsWith('/assets/')
      || url.pathname === '/plugins' || url.pathname.startsWith('/plugins/'))
  ) {
    url.pathname = `${staticPrefix}${url.pathname}`
    return url
  }
  const prefix = configuredBasePath()
  if (prefix === undefined) return url
  if (url.pathname !== '/api' && !url.pathname.startsWith('/api/')) return url
  url.pathname = `${prefix}${url.pathname}`
  return url
}
