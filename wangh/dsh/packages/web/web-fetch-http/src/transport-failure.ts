/**
 * Classify bounded fetch cause chains without exposing raw transport messages, credentials,
 * URLs or local paths to the model. Original errors remain on the provider's internal cause.
 * @module @deepseek-ai/dsh-web-fetch-http/transport-failure
 */

/** A classified transport failure with safe model-visible text. */
interface TransportFailure {
  code: string
  message: string
}

/** Stable failure identity, safe summary and recovery advice for known system codes. */
interface FailureClass {
  readonly code: string
  readonly summary: string
  readonly nextStep: string
  readonly systemCodes: readonly string[]
}

const UNREACHABLE: FailureClass = {
  code: 'WEB_FETCH_NETWORK_UNREACHABLE',
  summary: 'the network or host is unreachable',
  nextStep: 'Check network or proxy settings, or use another source.',
  systemCodes: ['ENETUNREACH', 'EHOSTUNREACH', 'ENETDOWN', 'EHOSTDOWN'],
}

const FAILURE_CLASSES: readonly FailureClass[] = [
  {
    code: 'WEB_FETCH_DNS_FAILED',
    summary: 'could not resolve the host name',
    nextStep: 'Check the URL and DNS or proxy settings, or use another source.',
    systemCodes: ['ENOTFOUND', 'EAI_AGAIN', 'EAI_FAIL', 'EAI_NONAME', 'EAI_NODATA'],
  },
  {
    code: 'WEB_FETCH_CONNECTION_REFUSED',
    summary: 'the server refused the connection',
    nextStep: 'Check the server address and port, or use another source.',
    systemCodes: ['ECONNREFUSED'],
  },
  {
    code: 'WEB_FETCH_CONNECTION_TIMEOUT',
    summary: 'the connection timed out',
    nextStep: 'Check network or proxy settings, retry later, or use another source.',
    systemCodes: ['ETIMEDOUT', 'UND_ERR_CONNECT_TIMEOUT'],
  },
  {
    code: 'WEB_FETCH_CERTIFICATE_INVALID',
    summary: 'the server certificate could not be verified',
    nextStep: 'Check the URL or use a source with a valid certificate.',
    systemCodes: [
      'CERT_HAS_EXPIRED', 'CERT_NOT_YET_VALID', 'CERT_REVOKED', 'CERT_UNTRUSTED', 'CERT_REJECTED',
      'CERT_SIGNATURE_FAILURE', 'DEPTH_ZERO_SELF_SIGNED_CERT', 'SELF_SIGNED_CERT_IN_CHAIN',
      'UNABLE_TO_GET_ISSUER_CERT', 'UNABLE_TO_GET_ISSUER_CERT_LOCALLY', 'UNABLE_TO_VERIFY_LEAF_SIGNATURE',
      'UNABLE_TO_DECRYPT_CERT_SIGNATURE', 'CERT_CHAIN_TOO_LONG', 'INVALID_CA', 'HOSTNAME_MISMATCH',
      'ERR_TLS_CERT_ALTNAME_INVALID',
    ],
  },
  {
    code: 'WEB_FETCH_CONNECTION_INTERRUPTED',
    summary: 'the connection was interrupted',
    nextStep: 'Check network or proxy settings, retry later, or use another source.',
    systemCodes: ['ECONNRESET', 'ECONNABORTED', 'EPIPE', 'UND_ERR_SOCKET'],
  },
  UNREACHABLE,
]

const UNCLASSIFIED = {
  code: 'WEB_FETCH_NETWORK_ERROR',
  summary: 'the network request failed',
  nextStep: 'Check the URL and network or proxy settings, or use another source.',
} as const

/** Cause hops followed below a rejection; deeper or cyclic chains stop here. */
const MAX_CAUSE_HOPS = 4
/** Aggregate attempts inspected and named; unseen attempts prevent a specific classification. */
const MAX_ATTEMPTS = 4
/** Character cap on the complete aggregate detail, including its omission count. */
const MAX_DETAIL_CHARS = 500

/**
 * Classify known Node/undici codes through four cause hops and up to four aggregate attempts.
 * Mixed classes stay generic, except an unreachable address family alongside one other class.
 * Raw messages and unknown code strings are never included in the returned text.
 * @param error - the request or body-read rejection.
 * @returns a stable error code, safe cause summary and next action.
 */
export function classifyTransportFailure(error: unknown): TransportFailure {
  const innermost = innermostCause(error)
  const aggregate = innermost instanceof AggregateError && innermost.errors.length > 0
  const attempts = aggregate ? innermost.errors.slice(0, MAX_ATTEMPTS).map(innermostCause) : [innermost]
  const omitted = aggregate ? innermost.errors.length - attempts.length : 0
  const systemCodes = attempts.map(systemCodeOf)
  const classes = new Set(systemCodes.map(code => FAILURE_CLASSES.find(entry => code !== undefined && entry.systemCodes.includes(code))))
  if (classes.size === 2) classes.delete(UNREACHABLE)
  const [only] = classes
  const failure = omitted === 0 && classes.size === 1 && only !== undefined ? only : UNCLASSIFIED
  const systemCode = omitted === 0 && new Set(systemCodes).size === 1 ? systemCodes[0] : undefined
  const detail = aggregate ? ` Attempts: ${attemptsDetail(systemCodes, omitted)}.` : ''
  return {
    code: failure.code,
    message: `${failure.summary}${systemCode === undefined ? '' : ` (${systemCode})`}.${detail} ${failure.nextStep}`,
  }
}

/** Follow only the bounded cause chain, without inspecting stack or message text. */
function innermostCause(error: unknown): unknown {
  let current = error
  for (let hop = 0; hop < MAX_CAUSE_HOPS && current instanceof Error && current.cause !== undefined; hop++) current = current.cause
  return current
}

/** Accept only known system codes; arbitrary provider strings may contain secrets. */
function systemCodeOf(error: unknown): string | undefined {
  if (!(error instanceof Error) || !('code' in error) || typeof error.code !== 'string') return undefined
  const code = error.code
  return FAILURE_CLASSES.some(entry => entry.systemCodes.includes(code)) ? code : undefined
}

/** Render safe attempt labels and count omitted attempts within the detail cap. */
function attemptsDetail(codes: readonly (string | undefined)[], omitted: number): string {
  const detail = codes.map(code => code ?? 'unclassified network failure').join('; ')
    + (omitted > 0 ? `; ${omitted} more` : '')
  return detail.length > MAX_DETAIL_CHARS ? `${detail.slice(0, MAX_DETAIL_CHARS - 1)}…` : detail
}
