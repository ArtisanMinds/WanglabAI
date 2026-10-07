/** Service-owned history import through the released format codecs and official persistence handles. */
import { isDeepStrictEqual } from 'node:util'
import type { Context } from '@deepseek-ai/cordis'
import type { SessionEvent } from '@deepseek-ai/dsh-session'
import { createSessionFormatCatalogWithChildren } from '@deepseek-ai/dsh-session-format-catalog'
import { SessionAlreadyExistsError, type SessionHandle } from '@deepseek-ai/dsh-session-persistence'
import { RemoteError } from '@deepseek-ai/dsh-typert-protocol'
import type { SessionImportHistoryRequest } from './types.ts'

/** Serializes imports per identity without activating an Agent or reissuing usage. */
export class SessionHistoryImporter {
  private readonly operations = new Map<string, Promise<void>>()
  /** @param ctx - controller scope with durable persistence and Session validation. */
  constructor(private readonly ctx: Context) {}

  /**
   * Import an exact format-labelled history prefix, or resume its interrupted append.
   * @param request - authenticated service-owned events, location, and original format version.
   * @param signal - cancellation before persistence work.
   * @returns only after the imported prefix reaches the persistence durability barrier.
   */
  async import(request: SessionImportHistoryRequest, signal: AbortSignal): Promise<void> {
    const previous = this.operations.get(request.sessionId) ?? Promise.resolve()
    const operation = previous.then(() => this.write(request, signal))
    const settled = operation.then(() => undefined, () => undefined)
    this.operations.set(request.sessionId, settled)
    try { await operation }
    finally { if (this.operations.get(request.sessionId) === settled) this.operations.delete(request.sessionId) }
  }

  private async write(request: SessionImportHistoryRequest, signal: AbortSignal): Promise<void> {
    signal.throwIfAborted()
    const persistence = this.ctx.get('sessionPersistence')
    if (persistence === undefined) throw new RemoteError('gateway/internal', 'History import requires persistence.', {})
    const first = request.events[0]
    const createdAt = first !== null && typeof first === 'object' && !Array.isArray(first) && typeof first.time === 'number'
      ? first.time : request.createdAt
    // WebUI imports contain no native child Sessions; declare that fact to the
    // official historical catalog and give its codec the physical v0 header.
    const restore = createSessionFormatCatalogWithChildren([]).createRestore({
      type: 'session', id: request.sessionId, version: request.formatVersion,
      cwd: request.cwd, createdAt, delegationDepth: 0,
      ...request.agentPreset === undefined ? {} : { agentPreset: request.agentPreset },
    }, { recovery: 'strict', validation: 'current' })
    for (const event of request.events) restore.decodeRow(event)
    const artifact = restore.finish()
    const events = artifact.events as SessionEvent[]
    const attached = this.ctx.sessions.get(request.sessionId)
    if (attached !== undefined) {
      this.assertSame(request.cwd, request.agentPreset, events, attached.header.cwd,
        attached.header.agentPreset, attached.snapshotEvents())
      await this.ctx.sessions.flush(attached)
      return
    }
    const prepared = this.ctx.sessions.prepare(request.sessionId, {
      seed: events, meta: { cwd: request.cwd, createdAt,
        ...request.agentPreset === undefined ? {} : { agentPreset: request.agentPreset } },
    })
    let handle: SessionHandle
    try { handle = await persistence.create(prepared.header, { signal }) }
    catch (error) {
      if (!(error instanceof SessionAlreadyExistsError)) throw error
      handle = await persistence.open(request.sessionId, 'write', { signal })
    }
    await using owned = handle
    const existing = (await owned.read(0, undefined, { signal })).events
    this.assertSame(prepared.header.cwd, prepared.header.agentPreset, events, owned.header.cwd,
      owned.header.agentPreset, existing)
    if (existing.length < events.length) await owned.append(events.slice(existing.length), { signal })
    await owned.flush({ signal })
  }

  private assertSame(cwd: string | undefined, preset: string | undefined, events: readonly SessionEvent[],
    existingCwd: string | undefined, existingPreset: string | undefined, existing: readonly SessionEvent[]): void {
    const compared = Math.min(existing.length, events.length)
    if (cwd !== existingCwd || preset !== existingPreset || !isDeepStrictEqual(existing.slice(0, compared), events.slice(0, compared))) {
      throw new RemoteError('session/history-conflict', 'This Session already has different history or creation settings.', {})
    }
  }
}
