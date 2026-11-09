/** Resolve transparent-proxy Fake-IP answers through an operator-selected DNS-over-HTTPS service. */
import { lookup } from 'node:dns/promises'
import { isIP } from 'node:net'
import { WebError } from '@deepseek-ai/dsh-web'
import { resolvePublicAddresses, type AddressResolver } from './network.ts'
import type { HttpFetchResolver } from './provider.ts'

/**
 * Keep normal DNS and IP validation; replace only synthetic 198.18.0.0/15 answers.
 * @param endpoint - trusted HTTPS DNS JSON endpoint from deployment configuration.
 * @param resolver - system lookup, injectable for network regressions.
 * @returns a resolver whose results still pass public-address and NAT64 validation.
 */
export function fakeIpResolver(endpoint: string, resolver: AddressResolver = lookup): HttpFetchResolver {
  const url = new URL(endpoint)
  if (url.protocol !== 'https:' || url.username || url.password || url.hash) {
    throw new Error('web-fetch-http: fakeIpDnsOverHttpsUrl must be an HTTPS URL without credentials or a fragment')
  }
  return async (hostname, signal) => {
    const resolved: AddressResolver = async (name, options) => {
      const answers = await resolver(name, options)
      if (answers.length === 0 || !answers.every(answer => isFakeIp(answer.address))) return answers
      const results = await Promise.all([1, 28].map(type => resolveDnsJson(url, name, type, signal)))
      return results.flat()
    }
    return await resolvePublicAddresses(hostname, signal, resolved)
  }
}

function isFakeIp(address: string): boolean {
  return isIP(address) === 4 && /^198\.(?:18|19)\./u.test(address)
}

async function resolveDnsJson(endpoint: URL, hostname: string, type: number, signal: AbortSignal) {
  const url = new URL(endpoint)
  url.searchParams.set('name', hostname)
  url.searchParams.set('type', String(type))
  const response = await fetch(url, {
    headers: { accept: 'application/dns-json' }, redirect: 'error', signal,
  })
  if (!response.ok) {
    await response.body?.cancel()
    throw new WebError(`Public DNS lookup failed (HTTP ${response.status})`, 'WEB_PROVIDER_ERROR')
  }
  const payload: unknown = JSON.parse(await readDnsBody(response))
  if (!isRecord(payload) || payload.Status !== 0 || (payload.Answer !== undefined && !Array.isArray(payload.Answer))) {
    throw new WebError('Public DNS lookup returned an unsuccessful or invalid answer', 'WEB_PROVIDER_ERROR')
  }
  const answers = Array.isArray(payload.Answer) ? payload.Answer : []
  return answers.flatMap((answer: unknown) => {
    if (!isRecord(answer)) throw new WebError('Public DNS lookup returned an invalid record', 'WEB_PROVIDER_ERROR')
    if (answer.type !== type) return []
    const family = type === 1 ? 4 : 6
    if (typeof answer.data !== 'string' || isIP(answer.data) !== family) {
      throw new WebError('Public DNS lookup returned an invalid address', 'WEB_PROVIDER_ERROR')
    }
    return [{ address: answer.data, family }]
  })
}

/** A DNS response cannot exceed the DNS protocol's 16-bit message length. */
async function readDnsBody(response: Response): Promise<string> {
  if (response.body === null) throw new WebError('Public DNS lookup returned no body', 'WEB_PROVIDER_ERROR')
  const reader = response.body.getReader()
  const decoder = new TextDecoder()
  let size = 0
  let body = ''
  try {
    for (;;) {
      const chunk = await reader.read()
      if (chunk.done) return body + decoder.decode()
      size += chunk.value.byteLength
      if (size > 65_535) {
        await reader.cancel()
        throw new WebError('Public DNS lookup returned an oversized answer', 'WEB_PROVIDER_ERROR')
      }
      body += decoder.decode(chunk.value, { stream: true })
    }
  } finally {
    reader.releaseLock()
  }
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null && !Array.isArray(value)
}
