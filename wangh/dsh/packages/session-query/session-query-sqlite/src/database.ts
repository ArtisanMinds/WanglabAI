/** Asynchronous ownership of the isolated search database and staged documents. */
import { Worker } from 'node:worker_threads'
import type { SessionEvent, SessionHeader, SessionLogOffset } from '@deepseek-ai/dsh-session'
import { SessionQueryError } from '@deepseek-ai/dsh-session-query'
import type { SessionQueryErrorCode } from '@deepseek-ai/dsh-session-query'
import type { JournalMode } from './schema.ts'

/** Detached metadata identifying documents retained inside the database Worker. */
export interface ObservedSession {
  header: SessionHeader
  inheritedEventCount: SessionLogOffset
  fingerprint: string
  token: number
}

/** One atomic replacement of persistent and connection-local index rows. */
export interface IndexChanges {
  persistentDeletes: string[]
  persistentChanges: Array<{ entry: ObservedSession; revision: string; generation: number }>
  liveDeletes: string[]
  liveChanges: Array<{ entry: ObservedSession; generation: number; persisted: boolean }>
  mainGeneration?: number
}

/** Commands accepted only by this package's database Worker. */
export type DatabaseCommand =
  | { kind: 'all'; sql: string; bindings: Array<string | number> }
  | { kind: 'exec'; sql: string }
  | { kind: 'observe'; header: SessionHeader; inheritedEventCount: SessionLogOffset; events: readonly SessionEvent[] }
  | { kind: 'reconcile'; changes: IndexChanges }
  | { kind: 'clear' }
  | { kind: 'close' }

/** Cancellation is shared so synchronous Worker loops can observe it without an event-loop turn. */
export interface DatabaseRequest {
  id: number
  command: DatabaseCommand
  cancellation: SharedArrayBuffer
}

/** Settled database operation, including rollback before a cancellation failure. */
export type DatabaseReply =
  | { id: number; ok: true; value: unknown }
  | { id: number; ok: false; message: string; code?: SessionQueryErrorCode }

/** One Worker owns the SQLite handle for its full service lifetime. */
export class SearchDatabase {
  private readonly worker: Worker
  private readonly pending = new Map<number, { resolve(value: unknown): void; reject(error: Error): void; cleanup(): void }>()
  private sequence = 0
  private failure: Error | undefined

  /** @param path - disposable derived database path. @param journalMode - configured SQLite journal mode. */
  constructor(path: string, journalMode: JournalMode) {
    const workerData = { path, journalMode }
    if (import.meta.url.endsWith('.ts')) {
      const entry = new URL('./worker.ts', import.meta.url)
      const bootstrap = [
        `import { register as registerEsm } from ${JSON.stringify(import.meta.resolve('tsx/esm/api'))}`,
        `import { register as registerCjs } from ${JSON.stringify(import.meta.resolve('tsx/cjs/api'))}`,
        'registerCjs()', 'registerEsm()',
        `await import(${JSON.stringify(entry.href)})`,
      ].join('\n')
      this.worker = new Worker(new URL(`data:text/javascript,${encodeURIComponent(bootstrap)}`), { workerData, execArgv: [] })
    } else {
      this.worker = new Worker(new URL('./worker.cjs', import.meta.url), { workerData, execArgv: [] })
    }
    this.worker.on('message', (value: unknown) => { this.receive(value) })
    this.worker.on('error', (error) => { this.fail(error) })
    this.worker.on('exit', (code) => { this.fail(new Error(`session-search Worker exited (code ${code})`)) })
    this.worker.unref()
  }

  /**
   * Read detached rows without running SQLite on the Host event loop.
   * @param sql - package-owned read statement.
   * @param bindings - positional values.
   * @param signal - operation cancellation.
   * @returns detached result rows.
   */
  async all<T>(sql: string, bindings: Array<string | number> = [], signal?: AbortSignal): Promise<T[]> {
    const rows = await this.request({ kind: 'all', sql, bindings }, signal)
    if (!Array.isArray(rows)) throw new Error('session-search Worker returned invalid result rows')
    return rows as T[]
  }

  /**
   * Dispatch one operation and await its transaction or cancellation settlement.
   * @param command - package-owned database operation.
   * @param signal - cancellation observed before transaction commit.
   * @returns the Worker result after settlement.
   */
  request(command: DatabaseCommand, signal?: AbortSignal): Promise<unknown> {
    if (this.failure !== undefined) return Promise.reject(this.failure)
    if (signal?.aborted) return Promise.reject(new SessionQueryError('session-search aborted', 'SESSION_QUERY_ABORTED'))
    const cancellation = new SharedArrayBuffer(Int32Array.BYTES_PER_ELEMENT)
    const flag = new Int32Array(cancellation)
    const abort = (): void => { Atomics.store(flag, 0, 1) }
    const id = ++this.sequence
    const result = new Promise<unknown>((resolve, reject) => {
      this.pending.set(id, { resolve, reject, cleanup: () => { signal?.removeEventListener('abort', abort) } })
      signal?.addEventListener('abort', abort, { once: true })
      this.worker.ref()
      try {
        this.worker.postMessage({ id, command, cancellation } satisfies DatabaseRequest)
      } catch (error: unknown) {
        this.fail(error instanceof Error ? error : new Error('session-search Worker dispatch failed', { cause: error }))
      }
    })
    return result
  }

  /** Stop the database owner. @returns completion after the database handle and Worker have stopped. */
  async close(): Promise<void> {
    try {
      if (this.failure === undefined) await this.request({ kind: 'close' })
    } finally {
      await this.worker.terminate()
    }
  }

  /** Release observations without inheriting a cancelled search signal. @returns completion after staged documents are released. */
  async discardObservations(): Promise<void> {
    if (this.failure === undefined) await this.request({ kind: 'clear' })
  }

  private receive(value: unknown): void {
    if (typeof value !== 'object' || value === null
      || typeof (value as { id?: unknown }).id !== 'number'
      || typeof (value as { ok?: unknown }).ok !== 'boolean') {
      this.fail(new Error('session-search Worker returned an invalid response'))
      return
    }
    const reply = value as DatabaseReply
    const pending = this.pending.get(reply.id)
    if (pending === undefined) {
      this.fail(new Error('session-search Worker returned an unknown operation'))
      return
    }
    this.pending.delete(reply.id)
    pending.cleanup()
    if (reply.ok) pending.resolve(reply.value)
    else pending.reject(new SessionQueryError(reply.message, reply.code ?? 'SESSION_QUERY_INDEX_FAILED'))
    if (this.pending.size === 0) this.worker.unref()
  }

  private fail(error: Error): void {
    this.failure ??= error
    for (const pending of this.pending.values()) { pending.cleanup(); pending.reject(this.failure) }
    this.pending.clear()
    this.worker.unref()
  }
}
