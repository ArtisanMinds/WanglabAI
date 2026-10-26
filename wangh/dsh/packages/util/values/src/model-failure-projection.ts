/** Stable failure metadata retained by client event projections. */
export interface DisplayFailure {
  readonly code?: string
  readonly message: string
}

const STABLE_FAILURE_CODES = new Set([
  'ACCOUNT_SIGNED_OUT', 'ACCOUNT_SIGN_IN_REQUIRED', 'ACCOUNT_QUOTA', 'QUOTA', 'HTTP_402',
  'MISSING_CREDENTIAL', 'INVALID_CREDENTIAL', 'ACCOUNT_TOKEN_INVALID', 'AUTH', 'HTTP_401', 'HTTP_403',
  'RATE_LIMIT', 'HTTP_429', 'CONTEXT_WINDOW_EXCEEDED', 'CONTEXT_BUDGET_EXCEEDED',
  'UNSUPPORTED_CONTENT', 'UNSUPPORTED_OPTION', 'INVALID_REQUEST', 'UNKNOWN_MODEL', 'INVALID_CONFIG',
  'NO_ADAPTER', 'DISCOVERY_FAILED', 'UNSUPPORTED_PROTOCOL', 'TIMEOUT', 'LLM_STREAM_IDLE_TIMEOUT',
  'EMPTY_RESPONSE', 'NATIVE_COMPACTION_UNSUPPORTED', 'SERVER', 'TRANSPORT', 'NETWORK',
])

function recordOf(value: unknown): Record<string, unknown> | null {
  return typeof value === 'object' && value !== null ? value as Record<string, unknown> : null
}

function messageOf(value: unknown): string {
  if (typeof value === 'string') return value
  const record = recordOf(value)
  return typeof record?.message === 'string' ? record.message : ''
}

function inferredCode(message: string): string | undefined {
  if (/no credential|missing credential|credential.{0,24}(?:not set|unavailable)|apiKeyEnv/i.test(message)) {
    return 'MISSING_CREDENTIAL'
  }
  if (/insufficient[_\s-]*(?:quota|balance|credits?)|(?:quota|balance|credits?).{0,24}(?:exhausted|depleted|insufficient)/i.test(message)) {
    return 'QUOTA'
  }
  if (/\b429\b|rate.?limit/i.test(message)) return 'RATE_LIMIT'
  if (/context.{0,30}(?:window|length).{0,20}(?:exceed|limit)|too many tokens/i.test(message)) {
    return 'CONTEXT_WINDOW_EXCEEDED'
  }
  if (/\b(?:401|403)\b|invalid[_\s-]*api[_\s-]*key|authentication[_\s-]*error|unauthorized/i.test(message)) {
    return 'AUTH'
  }
  if (/\btimeout\b|timed out/i.test(message)) return 'TIMEOUT'
  if (/\b5\d\d\b|upstream|temporarily unavailable|service is busy/i.test(message)) return 'SERVER'
  return undefined
}

/**
 * Keep only stable routing metadata in client state; raw diagnostics remain in server/session logs.
 * @param failure - Model failure received from a session event or legacy history.
 * @returns Stable failure code without provider diagnostics.
 */
export function displayFailure(failure: unknown): DisplayFailure {
  const record = recordOf(failure)
  const suppliedCode = typeof record?.code === 'string' ? record.code : undefined
  const candidate = suppliedCode ?? inferredCode(messageOf(failure))
  const code = candidate !== undefined && (STABLE_FAILURE_CODES.has(candidate) || /^HTTP_5\d\d$/.test(candidate))
    ? candidate
    : undefined
  return { ...(code === undefined ? {} : { code }), message: '' }
}
