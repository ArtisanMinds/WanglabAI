import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { Response } from 'undici'
import { WebError } from '@deepseek-ai/dsh-web'
import { HttpFetchProvider } from '@deepseek-ai/dsh-web-fetch-http'
import { publicHttpNetwork, resolvePublicAddresses } from '../src/network.ts'

let provider: HttpFetchProvider

beforeEach(() => {
  vi.spyOn(publicHttpNetwork, 'resolve').mockResolvedValue([{ address: '192.0.2.1', family: 4 }])
  vi.spyOn(publicHttpNetwork, 'request')
  provider = new HttpFetchProvider({
    maxResponseBytes: 1_000,
    maxBodyChars: 1_000,
    timeoutMs: 5_000,
    maxRedirects: 0,
    userAgent: 'test-agent/1.0',
  })
})

afterEach(() => { vi.restoreAllMocks() })

function systemError(code: string, message = 'synthetic transport failure'): Error {
  return Object.assign(new Error(message), { code })
}

function fetchFailed(cause: unknown): TypeError {
  return new TypeError('fetch failed', { cause })
}

async function rejectionFor(error: unknown): Promise<WebError> {
  vi.mocked(publicHttpNetwork.request).mockRejectedValue(error)
  const rejection: unknown = await provider.fetch({ url: 'https://origin.test/' }).catch((thrown: unknown) => thrown)
  expect(rejection).toBeInstanceOf(WebError)
  if (!(rejection instanceof WebError)) throw new Error('expected a WebError')
  expect(rejection.cause).toBe(error)
  return rejection
}

describe('HttpFetchProvider transport failure classes', () => {
  it.each([
    ['ENOTFOUND', 'DNS_FAILED', 'could not resolve the host name'],
    ['EAI_AGAIN', 'DNS_FAILED', 'could not resolve the host name'],
    ['ECONNREFUSED', 'CONNECTION_REFUSED', 'the server refused the connection'],
    ['UND_ERR_CONNECT_TIMEOUT', 'CONNECTION_TIMEOUT', 'the connection timed out'],
    ['ETIMEDOUT', 'CONNECTION_TIMEOUT', 'the connection timed out'],
    ['HOSTNAME_MISMATCH', 'CERTIFICATE_INVALID', 'the server certificate could not be verified'],
    ['DEPTH_ZERO_SELF_SIGNED_CERT', 'CERTIFICATE_INVALID', 'the server certificate could not be verified'],
    ['CERT_HAS_EXPIRED', 'CERTIFICATE_INVALID', 'the server certificate could not be verified'],
    ['ERR_TLS_CERT_ALTNAME_INVALID', 'CERTIFICATE_INVALID', 'the server certificate could not be verified'],
    ['ECONNRESET', 'CONNECTION_INTERRUPTED', 'the connection was interrupted'],
    ['UND_ERR_SOCKET', 'CONNECTION_INTERRUPTED', 'the connection was interrupted'],
    ['ENETUNREACH', 'NETWORK_UNREACHABLE', 'the network or host is unreachable'],
    ['EHOSTUNREACH', 'NETWORK_UNREACHABLE', 'the network or host is unreachable'],
  ])('classifies a nested %s with a safe next action', async (systemCode, code, summary) => {
    const rejection = await rejectionFor(fetchFailed(systemError(systemCode)))
    expect(rejection.code).toBe(`WEB_FETCH_${code}`)
    expect(rejection.message).toContain(`web fetch failed: ${summary} (${systemCode}).`)
    expect(rejection.message).toContain('Check ')
  })

  it.each([
    systemError('EPROTO'),
    Object.assign(new Error('socket hang up'), { code: -54 }),
    new Error('bad port'),
    'socket closed',
    { privatePath: '/synthetic/private' },
    new Error(''),
  ])('contains an unknown rejection without echoing arbitrary text: %#', async (cause) => {
    const rejection = await rejectionFor(fetchFailed(cause))
    expect(rejection.code).toBe('WEB_FETCH_NETWORK_ERROR')
    expect(rejection.message).toBe('web fetch failed: the network request failed. Check the URL and network or proxy settings, or use another source.')
  })

  it('preserves the cause and class of a response-body read failure', async () => {
    const failure = fetchFailed(systemError('ECONNRESET', '/synthetic/internal/socket'))
    const body = new ReadableStream<Uint8Array>({ start(controller) { controller.error(failure) } })
    const close = vi.fn(async () => {})
    vi.mocked(publicHttpNetwork.request).mockResolvedValue({
      response: new Response(body, { headers: { 'content-type': 'text/plain' } }), close,
    })
    await expect(provider.fetch({ url: 'https://origin.test/' })).rejects.toMatchObject({
      code: 'WEB_FETCH_CONNECTION_INTERRUPTED', cause: failure,
      message: 'web fetch failed: the connection was interrupted (ECONNRESET). Check network or proxy settings, retry later, or use another source.',
    })
    expect(close).toHaveBeenCalledOnce()
  })
})

describe('HttpFetchProvider bounded aggregate diagnostics', () => {
  it('classifies one failure class across multiple addresses', async () => {
    const failure = fetchFailed(new AggregateError([systemError('ECONNREFUSED'), systemError('ECONNREFUSED')]))
    const rejection = await rejectionFor(failure)
    expect(rejection.code).toBe('WEB_FETCH_CONNECTION_REFUSED')
    expect(rejection.message).toContain('Attempts: ECONNREFUSED; ECONNREFUSED.')
  })

  it('classifies an unreachable address family by the other attempts', async () => {
    const rejection = await rejectionFor(fetchFailed(new AggregateError([systemError('ENETUNREACH'), systemError('ECONNREFUSED')])))
    expect(rejection.code).toBe('WEB_FETCH_CONNECTION_REFUSED')
    expect(rejection.message).toContain('Attempts: ENETUNREACH; ECONNREFUSED.')
  })

  it.each([
    [systemError('ETIMEDOUT'), systemError('ECONNREFUSED')],
    [systemError('ENETUNREACH'), new Error('unrecognized attempt')],
    [systemError('ENETUNREACH'), systemError('ECONNREFUSED'), systemError('ETIMEDOUT')],
  ])('retains a generic class for mixed or unknown attempts: %#', async (...attempts) => {
    expect((await rejectionFor(fetchFailed(new AggregateError(attempts)))).code).toBe('WEB_FETCH_NETWORK_ERROR')
  })

  it('names four attempts without an omission count', async () => {
    const rejection = await rejectionFor(new AggregateError(Array.from({ length: 4 }, () => systemError('ECONNREFUSED'))))
    expect(rejection.code).toBe('WEB_FETCH_CONNECTION_REFUSED')
    expect(rejection.message).toContain('Attempts: ECONNREFUSED; ECONNREFUSED; ECONNREFUSED; ECONNREFUSED.')
    expect(rejection.message).not.toContain('more')
  })

  it('counts uninspected attempts without classifying them or reading their causes', async () => {
    const unread = new Error('uninspected')
    Object.defineProperty(unread, 'cause', { get() { throw new Error('uninspected attempt was read') } })
    const rejection = await rejectionFor(new AggregateError([...Array.from({ length: 4 }, () => systemError('ECONNREFUSED')), unread]))
    expect(rejection.code).toBe('WEB_FETCH_NETWORK_ERROR')
    expect(rejection.message).toContain('Attempts: ECONNREFUSED; ECONNREFUSED; ECONNREFUSED; ECONNREFUSED; 1 more.')
  })

  it('does not expand an aggregate nested in an attempt', async () => {
    const inner = new AggregateError([systemError('ECONNREFUSED')], '/synthetic/private')
    const rejection = await rejectionFor(new AggregateError([inner]))
    expect(rejection.code).toBe('WEB_FETCH_NETWORK_ERROR')
    expect(rejection.message).toContain('Attempts: unclassified network failure.')
  })

  it('cuts a cyclic cause chain', async () => {
    const first = systemError('ECONNREFUSED')
    const second = new Error('second', { cause: first })
    first.cause = second
    expect((await rejectionFor(first)).code).toBe('WEB_FETCH_CONNECTION_REFUSED')
  })

  it('follows exactly four cause hops', async () => {
    let chain = new Error('fifth cause must not be inspected')
    chain = Object.assign(new Error('fourth cause', { cause: chain }), { code: 'ENOTFOUND' })
    for (let hop = 0; hop < 4; hop++) chain = new Error(`wrapper ${hop}`, { cause: chain })
    expect((await rejectionFor(chain)).code).toBe('WEB_FETCH_DNS_FAILED')
  })

  it('handles an empty aggregate without exposing its message', async () => {
    expect((await rejectionFor(fetchFailed(new AggregateError([], '/synthetic/private')))).code).toBe('WEB_FETCH_NETWORK_ERROR')
  })

  it.each([500, 501, 100_000])('bounds details for %i characters of secret-bearing error text', async (length) => {
    const secret = `https://proxy-user:proxy-secret@proxy.test/?token=synthetic-secret /synthetic/private/key C:\\synthetic\\private\\key Authorization: Bearer synthetic-token ${'x'.repeat(length)}`
    const rejection = await rejectionFor(fetchFailed(new AggregateError([
      systemError('ECONNRESET', secret), systemError(secret, secret),
    ], secret)))
    expect(rejection.message).toBe('web fetch failed: the network request failed. Attempts: ECONNRESET; unclassified network failure. Check the URL and network or proxy settings, or use another source.')
    expect(rejection.message.length).toBeLessThan(500)
  })
})

describe('HttpFetchProvider cancellation and network policy', () => {
  it('gives caller cancellation precedence over a classified network failure', async () => {
    const controller = new AbortController()
    vi.mocked(publicHttpNetwork.request).mockImplementation(async () => {
      controller.abort(new Error('synthetic cancel'))
      throw fetchFailed(systemError('ECONNRESET'))
    })
    await expect(provider.fetch({ url: 'https://origin.test/' }, controller.signal)).rejects.toMatchObject({ code: 'WEB_ABORTED' })
  })

  it.each(['127.0.0.1', '10.0.0.1', '169.254.169.254', '::1'])('keeps non-public destination %s blocked', async (host) => {
    await expect(resolvePublicAddresses(host, new AbortController().signal, async () => []))
      .rejects.toMatchObject({ code: 'WEB_BLOCKED_URL' })
    expect(publicHttpNetwork.request).not.toHaveBeenCalled()
  })
})
