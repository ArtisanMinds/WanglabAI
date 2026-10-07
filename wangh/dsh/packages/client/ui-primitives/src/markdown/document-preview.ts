/** Adapted from OpenCode's markdown cache/worker ownership: bounded reuse and one lazy worker. */
import type { PreviewWorkerResult } from './document-preview-worker.ts'

const cache = new Map<string, string>()
let cachedCharacters = 0
let serial = 0
let worker: Worker | undefined
let unavailable = typeof Worker === 'undefined'
let active: number | undefined
let idleTimer: ReturnType<typeof setTimeout> | undefined

interface Task {
  id: number
  source: string
  signal: AbortSignal
  resolve: (markdown: string) => void
  reject: (reason: unknown) => void
  abort: () => void
}
const tasks = new Map<number, Task>()

/** Read a completed conversion without loading the parser or showing a loading placeholder. */
export function cachedDocumentPreview(source: string): string | undefined {
  const value = cache.get(source)
  if (value !== undefined) { cache.delete(source); cache.set(source, value) }
  return value
}

function remember(source: string, markdown: string): void {
  cache.set(source, markdown)
  cachedCharacters += source.length + markdown.length
  while (cache.size > 64 || cachedCharacters > 2_000_000) {
    const oldest = cache.entries().next().value!
    cache.delete(oldest[0])
    cachedCharacters -= oldest[0].length + oldest[1].length
  }
}

function releaseWorker(): void {
  clearTimeout(idleTimer)
  idleTimer = undefined
  if (worker !== undefined) {
    worker.onmessage = null
    worker.onerror = null
    worker.terminate()
  }
  worker = undefined
}

function finish(task: Task, result: { markdown: string } | { error: unknown }): void {
  if (!tasks.delete(task.id)) return
  task.signal.removeEventListener('abort', task.abort)
  active = undefined
  if ('markdown' in result) {
    if (!cache.has(task.source)) remember(task.source, result.markdown)
    task.resolve(result.markdown)
  } else task.reject(result.error)
  queueMicrotask(pump)
}

function pump(): void {
  if (active !== undefined) return
  clearTimeout(idleTimer)
  const task = tasks.values().next().value
  if (task === undefined) {
    if (worker !== undefined) idleTimer = setTimeout(releaseWorker, 30_000)
    return
  }
  active = task.id
  const cached = cachedDocumentPreview(task.source)
  if (cached !== undefined) { finish(task, { markdown: cached }); return }
  if (!unavailable && worker === undefined) {
    try {
      worker = new Worker(new URL('./document-preview-worker.js', import.meta.url), { type: 'module' })
      worker.onmessage = (event: MessageEvent<PreviewWorkerResult>) => {
        const current = tasks.get(event.data.id)
        if (current === undefined || active !== current.id) return
        finish(current, 'markdown' in event.data ? event.data : { error: new Error(event.data.error) })
      }
      worker.onerror = () => {
        releaseWorker()
        unavailable = true
        active = undefined
        pump()
      }
    } catch {
      // Restricted browsers retain the existing parser path; cancellation still skips queued work.
      unavailable = true
    }
  }
  if (worker !== undefined) {
    worker.postMessage({ id: task.id, source: task.source })
    return
  }
  void import('./latex-preview.ts').then(({ latexPreviewMarkdown }) => {
    if (task.signal.aborted) return
    finish(task, { markdown: latexPreviewMarkdown(task.source) })
  }).catch(error => { finish(task, { error }) })
}

/**
 * Convert only requested, completed fragments; cache up to 64 results within a character budget.
 * @param source - Completed LaTeX source, limited by the preview owner.
 * @param signal - Cancels queued work or terminates the active parser when its view closes.
 * @returns Converted Markdown; rejects for cancellation or invalid source.
 */
export function documentPreview(source: string, signal: AbortSignal): Promise<string> {
  if (signal.aborted) return Promise.reject(signal.reason)
  const cached = cachedDocumentPreview(source)
  if (cached !== undefined) return Promise.resolve(cached)
  return new Promise((resolve, reject) => {
    const id = ++serial
    const abort = () => {
      if (!tasks.delete(id)) return
      if (active === id) { releaseWorker(); active = undefined }
      reject(signal.reason)
      pump()
    }
    tasks.set(id, { id, source, signal, resolve, reject, abort })
    signal.addEventListener('abort', abort, { once: true })
    pump()
  })
}
