import { describe, expect, it } from 'vitest'
import { displayFailure, modelFailureKind } from '../src/model-failure.ts'

describe('safe model failure presentation', () => {
  it('keeps stable failure codes and drops provider diagnostics from view state', () => {
    expect(displayFailure({ code: 'MISSING_CREDENTIAL', message: 'profile resolves SECRET_ENV and raw details' }))
      .toEqual({ code: 'MISSING_CREDENTIAL', message: '' })
    expect(displayFailure({ code: 'AUTH', message: 'secret=sk-sensitive' }))
      .toEqual({ code: 'AUTH', message: '' })
    expect(displayFailure({ code: 'route-secret-secret-value', message: 'private diagnostic text' }))
      .toEqual({ message: '' })
  })

  it('classifies known legacy messages before dropping their raw text', () => {
    expect(displayFailure({ message: 'llm-pi-ai no credential for provider route; apiKeyEnv is not set' }))
      .toEqual({ code: 'MISSING_CREDENTIAL', message: '' })
    expect(displayFailure({ message: 'insufficient_balance' })).toEqual({ code: 'QUOTA', message: '' })
    expect(displayFailure({ message: 'HTTP 429: rate limit reached' })).toEqual({ code: 'RATE_LIMIT', message: '' })
    expect(displayFailure({ message: 'private diagnostic text' })).toEqual({ message: '' })
  })

  it('maps provider failures without confusing missing credentials with quota', () => {
    expect(modelFailureKind('QUOTA')).toBe('quota')
    expect(modelFailureKind('ACCOUNT_QUOTA')).toBe('account-quota')
    expect(modelFailureKind('MISSING_CREDENTIAL')).toBe('missing-credential')
    expect(modelFailureKind('RATE_LIMIT')).toBe('rate-limit')
    expect(modelFailureKind('CONTEXT_WINDOW_EXCEEDED')).toBe('context-limit')
    expect(modelFailureKind('UNRECOGNIZED_PRIVATE_CODE')).toBe('generic')
  })
})
