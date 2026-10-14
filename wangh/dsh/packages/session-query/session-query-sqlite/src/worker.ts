/** SQLite and search-document work isolated from the Host event loop. */
import { createHash } from 'node:crypto'
import { parentPort, workerData } from 'node:worker_threads'
import type { DatabaseSync } from 'node:sqlite'
import type { SessionHeader, SessionLogOffset, SessionId } from '@deepseek-ai/dsh-session'
import { buildSessionEventSearchDocuments } from '@deepseek-ai/dsh-session-query/src/documents.ts'
import { SessionQueryError } from '@deepseek-ai/dsh-session-query/src/config.ts'
import type { SessionEventSearchDocument } from '@deepseek-ai/dsh-session-query'
import type { DatabaseRequest, DatabaseReply, ObservedSession, IndexChanges } from './database.ts'
import { openSearchDatabase } from './schema.ts'
import type { JournalMode } from './schema.ts'
import { sanitizeFtsText } from './fts-text.ts'

class DatabaseOwner {
  private readonly staged = new Map<number, SessionEventSearchDocument[]>()
  private sequence = 0
  private cancellation = new Int32Array(new SharedArrayBuffer(Int32Array.BYTES_PER_ELEMENT))

  constructor(private readonly db: DatabaseSync) {}

  dispatch(request: DatabaseRequest): unknown {
    this.cancellation = new Int32Array(request.cancellation)
    this.check()
    const command = request.command
    switch (command.kind) {
      case 'all': {
        const rows = this.db.prepare(command.sql).all(...command.bindings)
        this.check()
        return rows
      }
      case 'exec': this.db.exec(command.sql); return undefined
      case 'clear': this.staged.clear(); return undefined
      case 'close': this.staged.clear(); this.db.close(); return undefined
      case 'observe': {
        const { header, inheritedEventCount, events } = command
        const documents = buildSessionEventSearchDocuments(header.id, events)
        const fingerprint = createHash('sha256')
          .update(JSON.stringify({ header, inheritedEventCount, events }))
          .digest('base64url')
        this.check()
        const token = ++this.sequence
        this.staged.set(token, documents)
        return { header, inheritedEventCount, fingerprint, token } satisfies ObservedSession
      }
      case 'reconcile': this.reconcile(command.changes); return undefined
    }
  }

  private check(): void {
    if (Atomics.load(this.cancellation, 0) !== 0) {
      throw new SessionQueryError('session-search aborted', 'SESSION_QUERY_ABORTED')
    }
  }

  private documents(token: number): SessionEventSearchDocument[] {
    const documents = this.staged.get(token)
    if (documents === undefined) throw new Error('session-search staged documents were released')
    return documents
  }

  private reconcile(changes: IndexChanges): void {
    let began = false
    try {
      this.db.exec('BEGIN IMMEDIATE')
      began = true
      for (const id of changes.persistentDeletes) { this.check(); this._deleteSession('persisted', id as SessionId) }
      for (const { entry, revision, generation } of changes.persistentChanges) {
        this.check()
        this._replacePersistedSession(entry, revision, generation)
      }
      if (changes.mainGeneration !== undefined) {
        this.db.prepare('UPDATE search_state SET global_generation = ? WHERE singleton = 1').run(changes.mainGeneration)
      }
      for (const id of changes.liveDeletes) { this.check(); this._deleteSession('live', id as SessionId) }
      for (const { entry, generation, persisted } of changes.liveChanges) {
        this.check()
        this._replaceLiveSession(entry, generation, persisted)
      }
      this.check()
      this.db.exec('COMMIT')
    } catch (error: unknown) {
      if (began) {
        try {
          this.db.exec('ROLLBACK')
        } catch {
          // A failed rollback cannot replace the actionable SQLite failure.
        }
      }
      throw error
    } finally {
      this.staged.clear()
    }
  }

  private _deleteSession(source: 'persisted' | 'live', id: SessionId): void {
    const db = this.db
    if (source === 'persisted') {
      db.prepare('DELETE FROM persisted_docs WHERE session_id = ?').run(id)
      db.prepare('DELETE FROM persisted_sessions WHERE id = ?').run(id)
    } else {
      db.prepare('DELETE FROM temp.live_docs WHERE session_id = ?').run(id)
      db.prepare('DELETE FROM temp.live_sessions WHERE id = ?').run(id)
    }
  }

  private _replacePersistedSession(
    entry: ObservedSession,
    revision: string,
    generation: number,
  ): void {
    this._deleteSession('persisted', entry.header.id)
    const db = this.db
    db.prepare(`
      INSERT INTO persisted_sessions
        (id, version, created_at, cwd, parent_session, seed_length, delegation_depth, agent_preset, revision, generation)
      VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
    `).run(
      ...headerBindings(entry.header, entry.inheritedEventCount),
      revision,
      generation,
    )
    const insert = db.prepare(`
      INSERT INTO persisted_docs (text, session_id, seq, type, time, surface, codepoint_length)
      VALUES (?, ?, ?, ?, ?, ?, ?)
    `)
    for (const document of this.documents(entry.token)) {
      this.check()
      const text = sanitizeFtsText(document.text)
      insert.run(
        text,
        document.sessionId,
        document.seq,
        document.type,
        document.time,
        document.surface,
        Array.from(text).length,
      )
    }
  }

  private _replaceLiveSession(entry: ObservedSession, generation: number, persisted: boolean): void {
    this._deleteSession('live', entry.header.id)
    const db = this.db
    db.prepare(`
      INSERT INTO temp.live_sessions
        (id, version, created_at, cwd, parent_session, seed_length, delegation_depth, agent_preset, fingerprint, persisted, generation)
      VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
    `).run(
      ...headerBindings(entry.header, entry.inheritedEventCount),
      entry.fingerprint,
      persisted ? 1 : 0,
      generation,
    )
    const insert = db.prepare(`
      INSERT INTO temp.live_docs (text, session_id, seq, type, time, surface, codepoint_length)
      VALUES (?, ?, ?, ?, ?, ?, ?)
    `)
    for (const document of this.documents(entry.token)) {
      this.check()
      const text = sanitizeFtsText(document.text)
      insert.run(
        text,
        document.sessionId,
        document.seq,
        document.type,
        document.time,
        document.surface,
        Array.from(text).length,
      )
    }
  }

}

function headerBindings(
  header: SessionHeader,
  inheritedEventCount: SessionLogOffset,
): (string | number | null)[] {
  return [
    header.id,
    header.version,
    header.createdAt,
    header.cwd ?? null,
    header.parentSession ?? null,
    header.isSeeded ? inheritedEventCount : null,
    header.delegationDepth ?? null,
    header.agentPreset ?? null,
  ]
}


async function start(): Promise<void> {
  const port = parentPort
  if (port === null) throw new Error('session-search database requires a Worker message port')
  const input: unknown = workerData
  if (typeof input !== 'object' || input === null) throw new Error('invalid session-search Worker configuration')
  const config = input as { path?: unknown; journalMode?: unknown }
  if (typeof config.path !== 'string') throw new Error('invalid session-search Worker path')
  const mode = config.journalMode
  if (mode !== 'wal' && mode !== 'delete' && mode !== 'truncate' && mode !== 'persist') {
    throw new Error('invalid session-search Worker journal mode')
  }
  const journalMode: JournalMode = mode
  const owner = new DatabaseOwner(await openSearchDatabase(config.path, journalMode))
  port.on('message', (request: DatabaseRequest) => {
    let reply: DatabaseReply
    try {
      reply = { id: request.id, ok: true, value: owner.dispatch(request) }
    } catch (error: unknown) {
      reply = {
        id: request.id, ok: false,
        message: error instanceof Error ? error.message : 'session-search database operation failed',
        ...error instanceof SessionQueryError ? { code: error.code } : {},
      }
    }
    port.postMessage(reply)
  })
}
void start().catch((error: unknown) => { throw error })
