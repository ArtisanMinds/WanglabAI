/** Stable failure categories used to keep provider diagnostics out of chat UI. */
export type ModelFailureKind =
  | 'account-signed-out'
  | 'account-sign-in-required'
  | 'account-quota'
  | 'quota'
  | 'missing-credential'
  | 'invalid-credential'
  | 'rate-limit'
  | 'context-limit'
  | 'unsupported-content'
  | 'model-unavailable'
  | 'timeout'
  | 'server'
  | 'empty-response'
  | 'compaction-unsupported'
  | 'generic'

/**
 * Map stable provider codes to safe user-facing translation categories.
 * @param code - Stable model failure code.
 * @returns User-facing translation category.
 */
export function modelFailureKind(code: unknown): ModelFailureKind {
  if (typeof code !== 'string') return 'generic'
  if (code === 'ACCOUNT_SIGNED_OUT') return 'account-signed-out'
  if (code === 'ACCOUNT_SIGN_IN_REQUIRED') return 'account-sign-in-required'
  if (code === 'ACCOUNT_QUOTA') return 'account-quota'
  if (code === 'QUOTA' || code === 'HTTP_402') return 'quota'
  if (code === 'MISSING_CREDENTIAL') return 'missing-credential'
  if (code === 'INVALID_CREDENTIAL' || code === 'ACCOUNT_TOKEN_INVALID' || code === 'AUTH'
    || code === 'HTTP_401' || code === 'HTTP_403') return 'invalid-credential'
  if (code === 'RATE_LIMIT' || code === 'HTTP_429') return 'rate-limit'
  if (code === 'CONTEXT_WINDOW_EXCEEDED' || code === 'CONTEXT_BUDGET_EXCEEDED') return 'context-limit'
  if (code === 'UNSUPPORTED_CONTENT' || code === 'UNSUPPORTED_OPTION' || code === 'INVALID_REQUEST') {
    return 'unsupported-content'
  }
  if (code === 'UNKNOWN_MODEL' || code === 'INVALID_CONFIG' || code === 'NO_ADAPTER'
    || code === 'DISCOVERY_FAILED' || code === 'UNSUPPORTED_PROTOCOL') return 'model-unavailable'
  if (code === 'TIMEOUT' || code === 'LLM_STREAM_IDLE_TIMEOUT') return 'timeout'
  if (code === 'EMPTY_RESPONSE') return 'empty-response'
  if (code === 'NATIVE_COMPACTION_UNSUPPORTED') return 'compaction-unsupported'
  if (code === 'SERVER' || code === 'TRANSPORT' || code === 'NETWORK' || /^HTTP_5\d\d$/.test(code)) {
    return 'server'
  }
  return 'generic'
}
