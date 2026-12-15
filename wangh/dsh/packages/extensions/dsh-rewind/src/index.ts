import type {} from '@deepseek-ai/dsh-api-session-controller'
import type { Context } from '@deepseek-ai/cordis'
import type { Agent } from '@deepseek-ai/dsh-agent'
import type { Session, SessionId } from '@deepseek-ai/dsh-session'
import z from '@deepseek-ai/schemastery'
import { listRewindCandidates } from './rewind.ts'
import { CONTRACT_VERSION, RewindEngine, seqOfUserMessage } from './engine.ts'

export const name = 'dsh-rewind'
export const inject = ['connection']
export interface Config {}
export const Config = z.object({})
const CONTRACT_HEALTH_PATH = '/api/dsh-rewind/v1/health'
const CONTRACT_PREVIEW_PATH = '/api/dsh-rewind/v1/preview'
const CONTRACT_COMMIT_PATH = '/api/dsh-rewind/v1/commit'
const REWIND_CANDIDATES_PATH = '/api/dsh-rewind/candidates'

/** Handler shape of the Host Connection exact Fetch registry. */
type RewindFetchHandler = (request: Request) => Promise<Response>

/** One exact Fetch route this plugin registers on `ctx.connection`. */
interface RewindFetchRoute {
  readonly path: string
  readonly methods: readonly ('GET' | 'POST')[]
  readonly requestBody: 'buffered'
  readonly fetch: RewindFetchHandler
}

/** The slice of `ctx.connection` this plugin registers on. */
interface RewindFetchHost {
  readonly fetch: { register(route: RewindFetchRoute): () => Promise<void> }
}

type ResolveAgent = (sessionId: SessionId) => Promise<Agent | undefined>

/** True for a plain object payload. */
function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null && !Array.isArray(value)
}

/** JSON envelope of the candidate read. */
type CandidatesResult =
  | { readonly ok: true; readonly value: { readonly candidates: unknown } }
  | { readonly ok: false; readonly error: { readonly code: string; readonly message: string; readonly details: object } }

/** Build the candidate handler. */
function createCandidatesHandler(resolveAgent: ResolveAgent): RewindFetchHandler {
  return async (request) => {
    const failure = (code: string, message: string): Response => Response.json({
      ok: false,
      error: { code, message, details: {} },
    } satisfies CandidatesResult)
    try {
      if (request.headers.get('content-type')?.split(';', 1)[0]?.trim().toLowerCase() !== 'application/json') {
        return new Response('content type must be application/json', { status: 415 })
      }
      let payload: unknown
      try {
        payload = await request.json()
      } catch {
        return failure('rewind/bad-request', 'body is not JSON')
      }
      if (!isRecord(payload)) return failure('rewind/bad-request', 'invalid payload')
      const sessionId = payload['sessionId']
      if (typeof sessionId !== 'string' || sessionId.length === 0) {
        return failure('rewind/bad-request', 'sessionId must be a non-empty string')
      }
      const agent = await resolveAgent(sessionId as SessionId)
      if (agent === undefined) return failure('rewind/session-not-found', `session ${sessionId} is not attached`)
      // Full surface (the store's 100-candidate window), not the loaded chat window.
      return Response.json({
        ok: true,
        value: { candidates: listRewindCandidates(await agent.session.readEvents(), agent.session.surface.nodes) },
      } satisfies CandidatesResult)
    } catch (error) {
      return failure('rewind/failed', error instanceof Error ? error.message : String(error))
    }
  }
}

/** HTTP status of each stable contract failure. */
const CONTRACT_STATUS: Record<ContractErrorCode, number> = {
  'bad-request': 400,
  'session-not-found': 404,
  'target-missing': 404,
  'head-changed': 409,
  'turn-running': 409,
  'commit-in-flight': 409,
  'internal': 500,
}

/** The stable failure codes the v1 routes can return. */
type ContractErrorCode =
  | 'bad-request'
  | 'session-not-found'
  | 'target-missing'
  | 'head-changed'
  | 'turn-running'
  | 'commit-in-flight'
  | 'internal'

/** Encode one failed contract response. */
function contractFailure(code: ContractErrorCode, message: string): Response {
  return Response.json({ ok: false, error: { code, message } }, { status: CONTRACT_STATUS[code] })
}

/** Encode one successful contract response. */
function contractSuccess(value: unknown): Response {
  return Response.json({ ok: true, value })
}

/** Read a JSON-object request body, or the response refusing it. */
async function readContractPayload(request: Request): Promise<
  { readonly ok: true; readonly payload: Record<string, unknown> } | { readonly ok: false; readonly response: Response }
> {
  const contentType = request.headers.get('content-type')?.split(';', 1)[0]?.trim().toLowerCase()
  if (contentType !== 'application/json') {
    return { ok: false, response: contractFailure('bad-request', 'content-type must be application/json') }
  }
  let payload: unknown
  try {
    payload = await request.json()
  } catch {
    return { ok: false, response: contractFailure('bad-request', 'body is not JSON') }
  }
  if (!isRecord(payload)) {
    return { ok: false, response: contractFailure('bad-request', 'body must be a JSON object') }
  }
  return { ok: true, payload }
}

/** The inputs one mounted contract adapter needs. */
export interface ContractRouteDeps {
  readonly engine: RewindEngine
  readonly resolveAgent: ResolveAgent
  readonly logError: (message: string) => void
}

/** Build the three exact route handlers of the public v1 contract. */
export function createContractHandlers(deps: ContractRouteDeps): {
  readonly health: RewindFetchHandler
  readonly preview: RewindFetchHandler
  readonly commit: RewindFetchHandler
} {
  /** Resolve one payload's session to its live agent, or the contract failure. */
  const agentOf = async (payload: Record<string, unknown>): Promise<Agent | Response> => {
    const sessionId = payload['sessionId']
    if (typeof sessionId !== 'string' || sessionId.length === 0) {
      return contractFailure('bad-request', 'sessionId must be a non-empty string')
    }
    const agent = await deps.resolveAgent(sessionId as SessionId)
    if (agent === undefined) {
      return contractFailure('session-not-found', `session ${sessionId} is not attached`)
    }
    return agent
  }

  const health: RewindFetchHandler = async () => contractSuccess({ contract: CONTRACT_VERSION })

  /** The action seat identifies messages by id. Existing callers can still pass a log position. */
  const targetSeqOf = async (payload: Record<string, unknown>, session: Session): Promise<number | Response> => {
    const seq = payload['seq']
    const messageId = payload['messageId']
    if (seq !== undefined) {
      if (messageId !== undefined) return contractFailure('bad-request', 'give either seq or messageId')
      if (typeof seq !== 'number' || seq < 0 || !Number.isSafeInteger(seq + 1)) {
        return contractFailure('bad-request', 'seq must be a non-negative integer')
      }
      return seq
    }
    if (typeof messageId !== 'string' || messageId.length === 0) {
      return contractFailure('bad-request', 'either seq or messageId is required')
    }
    const resolved = seqOfUserMessage(await session.readEvents(), messageId)
    return resolved === undefined
      ? contractFailure('target-missing', `no user message with id ${messageId}`)
      : resolved
  }

  const preview: RewindFetchHandler = async (request) => {
    const parsed = await readContractPayload(request)
    if (!parsed.ok) return parsed.response
    const agent = await agentOf(parsed.payload)
    if (agent instanceof Response) return agent
    const seq = await targetSeqOf(parsed.payload, agent.session)
    if (seq instanceof Response) return seq
    const result = await deps.engine.preview({ session: agent.session, seq })
    if (!result.ok) {
      if (result.code === 'internal') deps.logError(`[dsh-rewind] preview failed: ${result.message}`)
      return contractFailure(result.code, result.message)
    }
    const { headSeq, withdraw } = result.value
    return contractSuccess({
      headSeq,
      withdraw,
    })
  }

  const commit: RewindFetchHandler = async (request) => {
    const parsed = await readContractPayload(request)
    if (!parsed.ok) return parsed.response
    const agent = await agentOf(parsed.payload)
    if (agent instanceof Response) return agent
    const headSeq = parsed.payload['headSeq']
    const mode = parsed.payload['mode']
    if (typeof headSeq !== 'number' || !Number.isSafeInteger(headSeq)) {
      return contractFailure('bad-request', 'headSeq must be an integer')
    }
    if (mode !== 'conversation') {
      return contractFailure('bad-request', 'only conversation rewind is enabled')
    }
    const seq = await targetSeqOf(parsed.payload, agent.session)
    if (seq instanceof Response) return seq
    const result = await deps.engine.commit({ agent, seq, headSeq })
    if (!result.ok) {
      if (result.code === 'internal') deps.logError(`[dsh-rewind] commit failed: ${result.message}`)
      return contractFailure(result.code, result.message)
    }
    return contractSuccess({ conversation: result.value.conversation })

  }

  /** Convert an unexpected adapter fault into the contract's `internal`. */
  const guard = (handler: RewindFetchHandler): RewindFetchHandler => async (request) => {
    try {
      return await handler(request)
    } catch (error) {
      deps.logError(`[dsh-rewind] contract route failed: ${error instanceof Error ? error.message : String(error)}`)
      return contractFailure('internal', 'internal error')
    }
  }
  return { health: guard(health), preview: guard(preview), commit: guard(commit) }
}

export function apply(ctx: Context): void {
  const engine = new RewindEngine()
  ctx.inject(['connection'], (scope) => {
    const connection = (scope as unknown as { readonly connection?: RewindFetchHost }).connection
    if (connection === undefined) return
    const resolveAgent: ResolveAgent = async sessionId => {
      const live = scope.get('agents')?.get(sessionId)
      if (live !== undefined) return live
      const controller = scope.get('sessionController')
      if (controller === undefined) return undefined
      const resolved = await controller.resolveAgent(sessionId)
      if ('error' in resolved) {
        if (resolved.error.code === 'session/not-found') return undefined
        throw resolved.error
      }
      return resolved.agent
    }
    const contract = createContractHandlers({ engine, resolveAgent, logError: message => ctx.logger.error(message) })
    const register = (path: string, methods: readonly ('GET' | 'POST')[], fetch: RewindFetchHandler): void => {
      scope.effect(() => connection.fetch.register({ path, methods, requestBody: 'buffered', fetch }), `dsh-rewind ${path} route`)
    }
    register(CONTRACT_HEALTH_PATH, ['GET'], contract.health)
    register(CONTRACT_PREVIEW_PATH, ['POST'], contract.preview)
    register(CONTRACT_COMMIT_PATH, ['POST'], contract.commit)
    register(REWIND_CANDIDATES_PATH, ['POST'], createCandidatesHandler(resolveAgent))
  })
}
