/**
 * Register a DeepSeek-backed provider in `ctx.web`. It calls the Anthropic-compatible Messages API
 * with native `web_search_20250305`. `ctx.deepseekAuth` releases its credential: a search initiated by
 * a Session whose latest model request used the DeepSeek account route authenticates with the account
 * sign-in when the search endpoint has the origin of that route's base URL and the account service
 * allows the endpoint; every other search reuses `DEEPSEEK_API_KEY`. The provider
 * does not reuse `DEEPSEEK_BASE_URL`; auxiliary search has its own endpoint configuration. The
 * provider reports itself not ready for a model request whose search would have no credential.
 * WangH run routes additionally register `model-hosted`, using the signed run credential and gateway relay.
 * @module @deepseek-ai/dsh-web-search-deepseek
 */
import { Buffer } from 'node:buffer'
import { createHash } from 'node:crypto'
import type { Volatile } from '@deepseek-ai/cordis'

import type { Context } from '@deepseek-ai/cordis'
import z from '@deepseek-ai/schemastery'
import type {} from '@deepseek-ai/dsh-agent'
import { credentialRef } from '@deepseek-ai/dsh-credentials'
import type { DeepSeekAuthRequest } from '@deepseek-ai/dsh-deepseek-auth'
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
} from './provider.ts'
import type { DeepSeekSearchProviderOptions } from './provider.ts'
import { HostedSearchProvider } from './hosted-provider.ts'
import type { HostedSearchProviderOptions, HostedSearchRoute } from './hosted-provider.ts'
import { fetchHostedTools, optionalHostedCredential, type HostedWebTool } from './hosted-tools.ts'

export { mapDeepSeekToolsSearch } from './hosted-tools.ts'

export {
  DeepSeekSearchProvider,
  DEEPSEEK_DEFAULT_API_VERSION,
  DEEPSEEK_DEFAULT_BASE_URL,
  DEEPSEEK_DEFAULT_MAX_TOKENS,
  DEEPSEEK_DEFAULT_MAX_USES,
  DEEPSEEK_DEFAULT_MODEL,
  DEEPSEEK_PROVIDER_ID,
} from './provider.ts'
export type { DeepSeekSearchLlmRequest, DeepSeekSearchProviderOptions } from './provider.ts'
export {
  HostedSearchProvider,
  HOSTED_SEARCH_PROVIDER_ID,
  mapHostedAnthropicResponse,
  mapHostedGeminiResponse,
  mapHostedResponsesResponse,
} from './hosted-provider.ts'
export type {
  HostedSearchFamily,
  HostedSearchProtocol,
  HostedSearchProviderOptions,
  HostedSearchRequestRecord,
  HostedSearchRoute,
} from './hosted-provider.ts'

/** Cordis plugin name used by loader diagnostics. */
export const name = 'web-search-deepseek'

/** The web seam this provider registers into, and the DeepSeek authentication its searches ask for credentials. */
export const inject = ['web', 'deepseekAuth']

const DEFAULT_API_KEY_ENV = 'DEEPSEEK_API_KEY'
const WANGLAB_PROVIDER_PREFIX = 'wanglab-run-'
const WANGLAB_FLASH_PROVIDER_SUFFIX = '-flash'
/** Prefix shared with backend `harness_search_credential_ref`. */
export const WANGLAB_SEARCH_CREDENTIAL_PREFIX = 'WANGLAB_SEARCH_'
const WANGLAB_GATEWAY_URL_ENV = 'AGENT_HARNESS_GATEWAY_URL'

/** Plugin config (all optional — `apply` fills env-var and constant defaults). */
export interface Config {
  /** Literal DeepSeek API key; prefer {@link apiKeyEnv} so no secret enters configuration files. */
  apiKey: Volatile<string | undefined>
  /** Credential reference resolved for each search; defaults to `DEEPSEEK_API_KEY`. */
  apiKeyEnv: Volatile<string>
  /** Anthropic-compatible endpoint base; `/messages` is appended. */
  baseURL: Volatile<string | undefined>
  /** Anthropic-format model name. Defaults to `deepseek-v4-flash`. */
  model: Volatile<string>
  /** `anthropic-version` header value. Defaults to `2023-06-01`. */
  apiVersion: Volatile<string>
  /** Upper bound on generated tokens for the Messages request. Defaults to 4096. */
  maxTokens: Volatile<number>
  /** Maximum `web_search` server-tool uses per request. Defaults to 5. */
  maxUses: Volatile<number>
  /** Retained configuration field; hosted Search delegates the default count to the gateway. */
  toolsCount: Volatile<number>
  /** Maximum direct Search/Fetch JSON response bytes. Defaults to 5000000. */
  toolsMaxResponseBytes: Volatile<number>
  /** Maximum direct Fetch Markdown characters. Defaults to 100000. */
  toolsMaxBodyChars: Volatile<number>
  /** Include up to 128 characters of the recorded human question in direct Search. Defaults to true. */
  toolsSendOriginalQuestion: Volatile<boolean>
}

export const Config = z.object({
  apiKey: z.string().role('secret').volatile(),
  apiKeyEnv: z.string().role('credential-ref').default(DEFAULT_API_KEY_ENV).volatile(),
  // Declared here rather than only at the use site: a configuration surface
  // renders the resolved section, so a default the schema does not carry reads
  // there as no value at all.
  baseURL: z.string().volatile(),
  model: z.string().default(DEEPSEEK_DEFAULT_MODEL).volatile(),
  apiVersion: z.string().default(DEEPSEEK_DEFAULT_API_VERSION).volatile(),
  maxTokens: z.number().step(1).min(1).default(DEEPSEEK_DEFAULT_MAX_TOKENS).volatile(),
  maxUses: z.number().step(1).min(1).default(DEEPSEEK_DEFAULT_MAX_USES).volatile(),
  toolsCount: z.number().step(1).min(1).max(50).default(10).volatile(),
  toolsMaxResponseBytes: z.number().step(1).min(1).default(5_000_000).volatile(),
  toolsMaxBodyChars: z.number().step(1).min(1).default(100_000).volatile(),
  toolsSendOriginalQuestion: z.boolean().default(true).volatile(),
})

/**
 * Auxiliary-search endpoint, independent of the conversation adapter's
 * `$DEEPSEEK_BASE_URL` and selected protocol.
 */
const SEARCH_BASE_URL_ENV = 'DEEPSEEK_SEARCH_BASE_URL'

/** Settings namespace carrying this provider's endpoint, model, and key reference. */
export const WEB_SEARCH_DEEPSEEK_SETTINGS_NAMESPACE = 'web-search-deepseek'

/** Options for one search, with what the search asks `ctx.deepseekAuth`. */
type SearchOptions = DeepSeekSearchProviderOptions & {
  /**
   * The request a search to `endpoint` makes for a model request on `route`, or `undefined` when the literal key is
   * the only credential it can send.
   */
  readonly authRequest: (route: string | undefined, endpoint: string) => DeepSeekAuthRequest | undefined
}

type ResolvedConfig = { [K in keyof Config]: ReturnType<Config[K]['get']> }

/**
 * Derive the credential reference minted by the Wanglab control plane for one run.
 * @param runId - opaque Wanglab run id.
 * @returns the run-scoped credential reference.
 */
export function wanglabSearchCredentialRef(runId: string): string {
  const digest = createHash('sha256').update(runId, 'utf8').digest('hex')
  return `${WANGLAB_SEARCH_CREDENTIAL_PREFIX}${digest.slice(0, 24).toUpperCase()}`
}

/** Read signed routing claims; the WangH relay verifies the JWT before dispatch. */
function wanglabSearchClaims(token: string, flashChild: boolean): Record<string, unknown> {
  const encoded = token.split('.')[1]
  if (encoded === undefined) throw new Error('WangH search credential has no JWT payload')
  let claims: unknown
  try {
    claims = JSON.parse(Buffer.from(encoded, 'base64url').toString('utf8'))
  } catch (error: unknown) {
    throw new Error(`WangH search credential payload is invalid: ${String(error)}`)
  }
  if (typeof claims !== 'object' || claims === null || Array.isArray(claims)) {
    throw new Error('WangH search credential payload is not an object')
  }
  const childModel = 'search_child_model_id' in claims ? claims.search_child_model_id : undefined
  if (flashChild !== (typeof childModel === 'string' && childModel.trim().length > 0)) {
    throw new Error('WangH search credential does not match the initiating parent or Flash child route')
  }
  return claims as Record<string, unknown>
}

/** Read native search identity only after direct-tool capability selection. */
function wanglabSearchRoute(token: string, flashChild: boolean): HostedSearchRoute {
  const claims = wanglabSearchClaims(token, flashChild)
  const protocol = claims.search_protocol
  const model = claims.search_model_id
  const family = claims.search_family
  if (typeof protocol !== 'string' || protocol.trim().length === 0) throw new Error('WangH search credential names no protocol')
  if (typeof model !== 'string' || model.trim().length === 0) throw new Error('WangH search credential names no model')
  if (typeof family !== 'string' || family.trim().length === 0) throw new Error('WangH search credential names no model family')
  return {
    protocol: protocol.trim(), model: model.trim(), family: family.trim(),
    usesRunModel: 'search_uses_run_model' in claims && claims.search_uses_run_model === true,
  }
}

/** Capture the current WangH run, credentials, and log before asynchronous search. */
function resolveHostedOptions(ctx: Context, config: ResolvedConfig,
  hostedSearchFailures: WeakMap<object, import('./hosted-provider.ts').HostedSearchFailureState>): HostedSearchProviderOptions | undefined {
  const initiator = ctx.get('agents')?.currentInitiator()
  const session = initiator?.session
  const provider = initiator?.model.current()?.provider
  if (session === undefined || provider === undefined || !provider.startsWith(WANGLAB_PROVIDER_PREFIX)) return undefined
  const runId = provider.slice(WANGLAB_PROVIDER_PREFIX.length)
  const gatewayURL = launchEnvironmentOf(ctx).get(WANGLAB_GATEWAY_URL_ENV)?.value
  if (runId.length === 0 || gatewayURL === undefined || gatewayURL.length === 0) return undefined
  const flashChild = runId.endsWith(WANGLAB_FLASH_PROVIDER_SUFFIX)
  const relayRunId = flashChild ? runId.slice(0, -WANGLAB_FLASH_PROVIDER_SUFFIX.length) : runId
  if (relayRunId.length === 0) return undefined
  const ref = credentialRef(wanglabSearchCredentialRef(runId))
  let failureState = hostedSearchFailures.get(session)
  if (failureState === undefined) {
    failureState = {}
    hostedSearchFailures.set(session, failureState)
  }
  return {
    failureState,
    resolveCredential: async () => {
      const credentials = ctx.get('credentials')
      if (credentials !== undefined) return (await credentials.resolve(ref))?.value
      return launchEnvironmentOf(ctx).get(ref)?.value
    },
    credentialRef: ref,
    resolveRoute: token => wanglabSearchRoute(token, flashChild),
    baseURL: `${gatewayURL.replace(/\/$/u, '')}/api/v1/wanglab/agents/relay/runs/${encodeURIComponent(relayRunId)}`,
    apiVersion: config.apiVersion, maxTokens: config.maxTokens, maxUses: config.maxUses,
    webTools: {
      capabilities: token => {
        const claims = wanglabSearchClaims(token, flashChild)
        const tools = claims.web_tools
        if (tools === undefined) return []
        if (!Array.isArray(tools) || tools.some(tool => tool !== 'search' && tool !== 'fetch')) {
          throw new Error('WangH search credential has invalid web tool capabilities')
        }
        return tools as HostedWebTool[]
      },
      count: config.toolsCount,
      maxResponseBytes: config.toolsMaxResponseBytes,
      maxBodyChars: config.toolsMaxBodyChars,
      ...config.toolsSendOriginalQuestion ? {
        originalQuestion: session.deriveMessages().findLast(message => message.role === 'user' && message.source.kind === 'user')
          ?.content.flatMap(block => block.type === 'text' ? [block.text] : []).join('\n'),
      } : {},
    },
    recordRequest: request => { session.append('web/hosted-search-request', request) },
  }
}

/**
 * Project one resolved section into the options the provider serves its next
 * search with. Environment fallbacks stay here rather than in the provider:
 * every value it reads is already fully defaulted.
 * @param ctx - plugin context supplying the DeepSeek authentication, the Agent registry, and the environment.
 * @param config - the currently authoritative section.
 * @returns options for one search.
 */
function resolveOptions(
  ctx: Context, config: ResolvedConfig,
): SearchOptions {
  const reference = credentialRef(config.apiKeyEnv)
  const literalApiKey = config.apiKey !== undefined && config.apiKey.length > 0
    ? config.apiKey
    : undefined
  const baseURL = config.baseURL
    ?? launchEnvironmentOf(ctx).get(SEARCH_BASE_URL_ENV)?.value
    ?? DEEPSEEK_DEFAULT_BASE_URL
  const authRequest = (route: string | undefined, endpoint: string): DeepSeekAuthRequest | undefined => {
    // The account sign-in pays only for a conversation on the account route, and only through that route.
    const accountConversation = ctx.deepseekAuth.routeKind(route) === 'account'
    if (literalApiKey !== undefined && !accountConversation) return undefined
    return {
      consumer: name,
      // A literal key is this provider's own credential, so beside it only the account sign-in is asked for.
      accepts: literalApiKey === undefined ? ['account', 'api-key'] : ['account'],
      billing: accountConversation ? 'auto' : 'api-key',
      route,
      destination: { url: endpoint },
      // The referenced key is this provider's own too: it goes to the search endpoint, whatever the API-key route uses.
      connections: { 'api-key': { baseURL, reference } },
      // Official DeepSeek expects `x-api-key`; an Anthropic-compatible proxy may expect `Authorization: Bearer`.
      apiKeyHeaders: ['x-api-key', 'authorization'],
    }
  }
  return {
    ...literalApiKey === undefined ? {} : { apiKey: literalApiKey },
    authRequest,
    authorize: async (endpoint, signal) => {
      // The latest request context names the route that served the model
      // request which called this search, as account sign-out reads it.
      const route = ctx.get('agents')?.currentInitiator()?.session.requestContext()?.provider
      const request = authRequest(route, endpoint)
      return request === undefined ? undefined : await ctx.deepseekAuth.authorize(request, signal)
    },
    baseURL,
    model: config.model,
    apiVersion: config.apiVersion,
    maxTokens: config.maxTokens,
    maxUses: config.maxUses,
    recordRequest: (request) => {
      ctx.get('agents')?.currentInitiator()?.session.append(
        'web/deepseek-search-llm-request',
        request,
      )
    },
  }
}

/**
 * Whether the search a model request on `route` would make has a credential, checked in the order
 * the search resolves them: on the account route the account sign-in, when the search endpoint has the
 * origin of that route's base URL, then the API key. A route whose settings do not resolve, or a failed
 * read, answers false, because the search fails there instead of trying the next credential. Only
 * presence is checked: the API key's value is not read and the endpoint is not contacted, so a wrong
 * key or an endpoint without native search still counts as configured.
 * @param ctx - plugin context supplying the DeepSeek authentication.
 * @param options - options the next search would use.
 * @param route - provider route of the model request being assembled.
 * @returns whether the account sign-in or an API key is available to that search.
 */
async function searchConfigured(
  ctx: Context, options: SearchOptions, route: string | undefined,
): Promise<boolean> {
  const request = options.authRequest(route, `${options.baseURL}/messages`)
  for (const candidate of request === undefined ? [] : ctx.deepseekAuth.candidates(request)) {
    // The search stops at a route whose settings do not resolve before it reads any credential.
    if ('unresolved' in candidate) return false
    try { if (await candidate.configured()) return true }
    catch (_unreadableCredential) { return false /* The search fails on this read before it tries the next credential. */ }
  }
  return options.apiKey !== undefined
}

/**
 * Register the DeepSeek search provider with `ctx.web`. Its `ready()` answers whether a
 * search for a model request on the given route would have a credential to send.
 */
export function apply(ctx: Context, config: Config): void {
  const hostedSearchFailures = new WeakMap<object, import('./hosted-provider.ts').HostedSearchFailureState>()
  const current = (): ResolvedConfig => ({
    apiKey: config.apiKey.get(), apiKeyEnv: config.apiKeyEnv.get(), baseURL: config.baseURL.get(), model: config.model.get(),
    apiVersion: config.apiVersion.get(), maxTokens: config.maxTokens.get(), maxUses: config.maxUses.get(),
    toolsCount: config.toolsCount.get(), toolsMaxResponseBytes: config.toolsMaxResponseBytes.get(),
    toolsMaxBodyChars: config.toolsMaxBodyChars.get(), toolsSendOriginalQuestion: config.toolsSendOriginalQuestion.get(),
  })
  const options = () => resolveOptions(ctx, current())
  const provider = new DeepSeekSearchProvider(options)
  ctx.web.registerSearchProvider({
    id: provider.id,
    description: provider.description,
    available: () => provider.available(),
    ready: llmProvider => searchConfigured(ctx, options(), llmProvider),
    search: (request, signal) => provider.search(request, signal),
  })
  ctx.web.registerSearchProvider(new HostedSearchProvider(() => resolveHostedOptions(ctx, current(), hostedSearchFailures)))
  ctx.web.registerFetchProvider({
    id: 'model-hosted',
    available: () => resolveHostedOptions(ctx, current(), hostedSearchFailures) !== undefined,
    async fetch(request, signal) {
      const options = resolveHostedOptions(ctx, current(), hostedSearchFailures)
      if (options !== undefined) {
        const credential = await optionalHostedCredential(options, signal)
        if (credential !== undefined && options.webTools?.capabilities(credential).includes('fetch')) {
          return fetchHostedTools(options, credential, request, signal)
        }
      }
      return ctx.web.fetch(request, signal, 'http')
    },
  })
}
