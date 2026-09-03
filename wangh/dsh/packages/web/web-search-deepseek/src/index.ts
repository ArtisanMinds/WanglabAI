/**
 * Register a DeepSeek-backed provider in `ctx.web`. It supports native search
 * through Anthropic-compatible Messages or OpenAI Responses. The provider
 * reuses `DEEPSEEK_API_KEY` but not the chat-completions endpoint setting.
 * @module @deepseek-ai/dsh-web-search-deepseek
 */

import { createHash } from 'node:crypto'
import { Buffer } from 'node:buffer'
import type { Context } from '@deepseek-ai/cordis'
import z from '@deepseek-ai/schemastery'
import type {} from '@deepseek-ai/dsh-agent'
import { credentialRef } from '@deepseek-ai/dsh-credentials'
import { installSettingsSection, settingsNamespace } from '@deepseek-ai/dsh-settings'
import { launchEnvironmentOf } from '@deepseek-ai/dsh-launch-environment'
import type {} from '@deepseek-ai/dsh-session'
import type {} from '@deepseek-ai/dsh-web'
import {
  DeepSeekSearchProvider,
  DEEPSEEK_DEFAULT_API_VERSION,
  DEEPSEEK_DEFAULT_BASE_URL,
  DEEPSEEK_DEFAULT_MAX_TOKENS,
  DEEPSEEK_DEFAULT_MAX_USES,
  DEEPSEEK_DEFAULT_MODEL,
  DEEPSEEK_DEFAULT_PROTOCOL,
} from './provider.ts'
import type { DeepSeekSearchProtocol, DeepSeekSearchProviderOptions } from './provider.ts'
import {
  HostedSearchProvider,
} from './hosted-provider.ts'
import type {
  HostedSearchProviderOptions,
  HostedSearchRequestRecord,
} from './hosted-provider.ts'

export {
  DeepSeekSearchProvider,
  DEEPSEEK_DEFAULT_API_VERSION,
  DEEPSEEK_DEFAULT_BASE_URL,
  DEEPSEEK_DEFAULT_MAX_TOKENS,
  DEEPSEEK_DEFAULT_MAX_USES,
  DEEPSEEK_DEFAULT_MODEL,
  DEEPSEEK_DEFAULT_PROTOCOL,
  DEEPSEEK_PROVIDER_ID,
} from './provider.ts'
export {
  HostedSearchProvider,
  HOSTED_SEARCH_PROVIDER_ID,
  mapHostedAnthropicResponse,
  mapHostedGeminiResponse,
  mapHostedResponsesResponse,
} from './hosted-provider.ts'
export type {
  DeepSeekSearchLlmRequest,
  DeepSeekSearchProtocol,
  DeepSeekSearchProviderOptions,
} from './provider.ts'
export type {
  HostedSearchFamily,
  HostedSearchProtocol,
  HostedSearchProviderOptions,
  HostedSearchRequestRecord,
  HostedSearchRoute,
} from './hosted-provider.ts'

/** Cordis plugin name used by loader diagnostics. */
export const name = 'web-search-deepseek'

/** The web seam this provider registers into. */
export const inject = ['web']

const DEFAULT_API_KEY_ENV = 'DEEPSEEK_API_KEY'
const WANGLAB_PROVIDER_PREFIX = 'wanglab-run-'
/** Must stay byte-for-byte aligned with backend `harness_search_credential_ref`. */
export const WANGLAB_SEARCH_CREDENTIAL_PREFIX = 'WANGLAB_SEARCH_'
const WANGLAB_GATEWAY_URL_ENV = 'AGENT_HARNESS_GATEWAY_URL'

/** Plugin config (all optional — `apply` fills env-var and constant defaults). */
export interface Config {
  /** Literal DeepSeek API key; prefer {@link apiKeyEnv} so no secret enters configuration files. */
  apiKey?: string
  /** Credential reference resolved for each search; defaults to `DEEPSEEK_API_KEY`. */
  apiKeyEnv?: string
  /** Endpoint base; `/messages` or `/responses` is appended by {@link protocol}. */
  baseURL?: string
  /** Provider wire protocol. Defaults to Anthropic Messages. */
  protocol?: DeepSeekSearchProtocol
  /** Provider model name. Defaults to `deepseek-v4-flash`. */
  model?: string
  /** `anthropic-version` header value. Defaults to `2023-06-01`. */
  apiVersion?: string
  /** Upper bound on generated tokens for the Messages request. Defaults to 4096. */
  maxTokens?: number
  /** Maximum `web_search` server-tool uses per request. Defaults to 5. */
  maxUses?: number
}

export const Config: z<Config> = z.object({
  apiKey: z.string().role('secret'),
  apiKeyEnv: z.string().role('credential-ref').default(DEFAULT_API_KEY_ENV),
  // Declared here rather than only at the use site: a configuration surface
  // renders the resolved section, so a default the schema does not carry reads
  // there as no value at all.
  baseURL: z.string(),
  protocol: z.union(['anthropic-messages', 'openai-responses'] as const).default(DEEPSEEK_DEFAULT_PROTOCOL),
  model: z.string().default(DEEPSEEK_DEFAULT_MODEL),
  apiVersion: z.string().default(DEEPSEEK_DEFAULT_API_VERSION),
  maxTokens: z.number().step(1).min(1).default(DEEPSEEK_DEFAULT_MAX_TOKENS),
  maxUses: z.number().step(1).min(1).default(DEEPSEEK_DEFAULT_MAX_USES),
})

/**
 * Environment variable naming this provider's endpoint. Deliberately distinct
 * from `$DEEPSEEK_BASE_URL`, which belongs to the chat-completions adapter:
 * search speaks the Anthropic-compatible Messages API, so one variable cannot
 * serve both.
 */
const SEARCH_BASE_URL_ENV = 'DEEPSEEK_SEARCH_BASE_URL'

/** Settings namespace carrying this provider's endpoint, model, and key reference. */
export const WEB_SEARCH_DEEPSEEK_SETTINGS_NAMESPACE = settingsNamespace('web-search-deepseek')

/** Resolve the Wanglab control-plane run that initiated the current tool call. */
function initiatingWanglabRunId(ctx: Context): string | undefined {
  const initiator = ctx.get('agents')?.currentInitiator()
  const provider = initiator?.session.requestHeader()?.config.provider
    ?? initiator?.session.requestContext()?.provider
    ?? initiator?.options.provider
  if (typeof provider !== 'string' || !provider.startsWith(WANGLAB_PROVIDER_PREFIX)) return undefined
  const runId = provider.slice(WANGLAB_PROVIDER_PREFIX.length)
  return runId.length > 0 ? runId : undefined
}

/**
 * Derive the credential reference minted by the Wanglab control plane for one run.
 * @param runId - opaque Wanglab run id.
 * @returns the run-scoped credential reference.
 */
export function wanglabSearchCredentialRef(runId: string): string {
  const digest = createHash('sha256').update(runId, 'utf8').digest('hex')
  return `${WANGLAB_SEARCH_CREDENTIAL_PREFIX}${digest.slice(0, 24).toUpperCase()}`
}

/** Read only the signed search route claims; the WangH relay verifies the JWT. */
function wanglabSearchRoute(token: string): {
  protocol: string
  model: string
  family: string
  usesRunModel: boolean
} {
  const encoded = token.split('.')[1]
  if (encoded === undefined) throw new Error('WangH search credential has no JWT payload')
  let claims: unknown
  try {
    claims = JSON.parse(Buffer.from(encoded, 'base64url').toString('utf8')) as unknown
  } catch (error: unknown) {
    throw new Error(`WangH search credential payload is invalid: ${String(error)}`)
  }
  if (typeof claims !== 'object' || claims === null) {
    throw new Error('WangH search credential payload is not an object')
  }
  const route = claims as Record<string, unknown>
  const protocol = route.search_protocol
  const model = route.search_model_id
  const family = route.search_family
  if (typeof protocol !== 'string' || protocol.trim().length === 0) throw new Error('WangH search credential names no protocol')
  if (typeof model !== 'string' || model.trim().length === 0) {
    throw new Error('WangH search credential names no model')
  }
  if (typeof family !== 'string' || family.trim().length === 0) {
    throw new Error('WangH search credential names no model family')
  }
  return {
    protocol: protocol.trim(),
    model: model.trim(),
    family: family.trim(),
    usesRunModel: route.search_uses_run_model === true,
  }
}

/** Resolve the operation-scoped hosted-search route for the current WangH run. */
function resolveHostedOptions(ctx: Context, config: Config): HostedSearchProviderOptions | undefined {
  const runId = initiatingWanglabRunId(ctx)
  const gatewayURL = launchEnvironmentOf(ctx).get(WANGLAB_GATEWAY_URL_ENV)?.value
  if (runId === undefined || gatewayURL === undefined || gatewayURL.length === 0) return undefined
  const ref = credentialRef(wanglabSearchCredentialRef(runId))
  return {
    resolveCredential: async () => {
      const credentials = ctx.get('credentials')
      if (credentials !== undefined) return (await credentials.resolve(ref))?.value
      return launchEnvironmentOf(ctx).get(ref)?.value
    },
    credentialRef: ref,
    resolveRoute: wanglabSearchRoute,
    baseURL: `${gatewayURL.replace(/\/$/u, '')}/api/v1/wanglab/agents/relay/runs/${encodeURIComponent(runId)}`,
    apiVersion: config.apiVersion ?? DEEPSEEK_DEFAULT_API_VERSION,
    maxTokens: config.maxTokens ?? DEEPSEEK_DEFAULT_MAX_TOKENS,
    maxUses: config.maxUses ?? DEEPSEEK_DEFAULT_MAX_USES,
    recordRequest: (request: HostedSearchRequestRecord) => {
      ctx.get('agents')?.currentInitiator()?.session.append('web/hosted-search-request', request)
    },
  }
}

/**
 * Project one resolved section into the options the provider serves its next
 * search with. Environment fallbacks stay here rather than in the provider:
 * every value it reads is already fully defaulted.
 * @param ctx - plugin context supplying the credential and environment planes.
 * @param config - the currently authoritative section.
 * @returns options for one search.
 */
function resolveOptions(ctx: Context, config: Config): DeepSeekSearchProviderOptions {
  const runId = initiatingWanglabRunId(ctx)
  const apiKeyEnv = credentialRef(
    runId === undefined ? config.apiKeyEnv ?? DEFAULT_API_KEY_ENV : wanglabSearchCredentialRef(runId),
  )
  const literalApiKey = runId === undefined && config.apiKey !== undefined && config.apiKey.length > 0
    ? config.apiKey
    : undefined
  const configuredBaseURL = config.baseURL
    ?? launchEnvironmentOf(ctx).get(SEARCH_BASE_URL_ENV)?.value
    ?? DEEPSEEK_DEFAULT_BASE_URL
  return {
    ...literalApiKey === undefined ? {} : { apiKey: literalApiKey },
    resolveApiKey: async () => {
      const credentials = ctx.get('credentials')
      if (credentials !== undefined) return (await credentials.resolve(apiKeyEnv))?.value
      // Without the seam the environment is the whole credential plane.
      const ambient = launchEnvironmentOf(ctx).get(apiKeyEnv)
      return ambient !== undefined && ambient.value.length > 0 ? ambient.value : undefined
    },
    apiKeyEnv,
    protocol: config.protocol ?? DEEPSEEK_DEFAULT_PROTOCOL,
    baseURL: configuredBaseURL,
    model: config.model ?? DEEPSEEK_DEFAULT_MODEL,
    apiVersion: config.apiVersion ?? DEEPSEEK_DEFAULT_API_VERSION,
    maxTokens: config.maxTokens ?? DEEPSEEK_DEFAULT_MAX_TOKENS,
    maxUses: config.maxUses ?? DEEPSEEK_DEFAULT_MAX_USES,
    recordRequest: (request) => {
      ctx.get('agents')?.currentInitiator()?.session.append(
        'web/deepseek-search-llm-request',
        request,
      )
    },
  }
}

/** Register the DeepSeek search provider with `ctx.web`. */
export function apply(ctx: Context, config: Config): void {
  let current: () => Config = () => config
  installSettingsSection(ctx, WEB_SEARCH_DEEPSEEK_SETTINGS_NAMESPACE, Config, config, {
    setSource: (source) => {
      current = source
    },
    // The registration carries no resolved value: the provider projects the
    // section per search, so a committed change needs no re-registration.
    onChange: () => {},
  })
  ctx.web.registerSearchProvider(new DeepSeekSearchProvider(() => resolveOptions(ctx, current())))
  ctx.web.registerSearchProvider(new HostedSearchProvider(() => resolveHostedOptions(ctx, current())))
}
