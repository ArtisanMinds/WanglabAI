import { useCallback, useEffect, useRef, useState } from 'react'
import { randomUUID } from '@deepseek-ai/dsh-util-crypto'

/** User-visible state of one file transfer; failed files retain their own retry. */
export interface UploadRow {
  id: string
  name: string
  phase: 'pending' | 'uploading' | 'done' | 'error'
  percent?: number
  error?: string
}

/** One upload captures its destination before a user changes folder or conversation. */
export interface UploadTask {
  name: string
  run: (signal: AbortSignal, progress: (loaded: number, total: number) => void) => Promise<void>
}

interface Job { task: UploadTask; row: UploadRow; controller: AbortController }
interface Scope { disposed: boolean; jobs: Map<string, Job>; pending: string[]; active: number }

const newScope = (): Scope => ({ disposed: false, jobs: new Map(), pending: [], active: 0 })

/**
 * Session-owned upload UI with two concurrent transfers and explicit failed-file retries.
 * @param scopeKey - changing the conversation/workspace cancels its pending transfers.
 * @returns upload rows and intake/retry/removal actions.
 */
export function useUploadQueue(scopeKey: string) {
  const [rows, setRows] = useState<readonly UploadRow[]>([])
  const scopeRef = useRef(newScope())
  useEffect(() => {
    const scope = newScope()
    scopeRef.current = scope
    setRows(previous => previous.length === 0 ? previous : [])
    return () => {
      scope.disposed = true
      for (const job of scope.jobs.values()) job.controller.abort()
      scope.jobs.clear()
    }
  }, [scopeKey])
  const publish = useCallback((scope: Scope): void => {
    if (!scope.disposed && scope === scopeRef.current) setRows([...scope.jobs.values()].map(job => job.row))
  }, [])
  const pump = useCallback(function pump(scope: Scope): void {
    while (!scope.disposed && scope.active < 2 && scope.pending.length > 0) {
      const id = scope.pending.shift()!
      const job = scope.jobs.get(id)
      if (job === undefined) continue
      scope.active += 1
      job.row = { ...job.row, phase: 'uploading', percent: 0 }
      publish(scope)
      void Promise.resolve().then(() => {
        job.controller.signal.throwIfAborted()
        return job.task.run(job.controller.signal, (loaded, total) => {
          if (job.controller.signal.aborted) return
          const percent = total > 0 ? Math.min(100, Math.max(0, Math.floor(loaded / total * 100))) : 0
          if (percent === job.row.percent) return
          job.row = { ...job.row, percent }
          publish(scope)
        })
      }).then(() => {
        if (job.controller.signal.aborted) return
        scope.jobs.delete(id)
      }).catch((error: unknown) => {
        if (job.controller.signal.aborted) return
        job.row = { ...job.row, phase: 'error', error: error instanceof Error ? error.message : String(error) }
      }).finally(() => {
        scope.active -= 1
        publish(scope)
        pump(scope)
      })
    }
  }, [publish])
  const enqueue = useCallback((tasks: readonly UploadTask[]): void => {
    const scope = scopeRef.current
    // Completed transfers are represented by the file tree or attachment rail.
    for (const [id, job] of scope.jobs) if (job.row.phase === 'done') scope.jobs.delete(id)
    for (const task of tasks) {
      const id = randomUUID()
      scope.jobs.set(id, { task, row: { id, name: task.name, phase: 'pending', percent: 0 }, controller: new AbortController() })
      scope.pending.push(id)
    }
    publish(scope)
    pump(scope)
  }, [publish, pump])
  const retry = useCallback((id: string): void => {
    const scope = scopeRef.current
    const job = scope.jobs.get(id)
    if (job?.row.phase !== 'error') return
    job.controller = new AbortController()
    job.row = { id, name: job.row.name, phase: 'pending', percent: 0 }
    scope.pending.push(id)
    publish(scope)
    pump(scope)
  }, [publish, pump])
  const remove = useCallback((id: string): void => {
    const scope = scopeRef.current
    scope.jobs.get(id)?.controller.abort()
    scope.jobs.delete(id)
    publish(scope)
  }, [publish])
  const isBusy = useCallback(() => [...scopeRef.current.jobs.values()].some(job => ['pending', 'uploading'].includes(job.row.phase)), [])
  const count = useCallback(() => scopeRef.current.jobs.size, [])
  return { rows, enqueue, retry, remove,
    busy: rows.some(row => row.phase === 'pending' || row.phase === 'uploading'),
    isBusy, count,
  }
}
