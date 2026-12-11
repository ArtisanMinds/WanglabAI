/** Per-file composer attachment limit. */
export const MAX_COMPOSER_UPLOAD_BYTES = 50 * 1024 * 1024
/** Per-file workspace limit; the server also checks available storage. */
export const MAX_UPLOAD_BYTES = 512 * 1024 * 1024
/** Combined images and file attachments in one message. */
export const MAX_COMPOSER_FILES = 20

interface UploadResult {
  kind: 'complete'
  status: number
  statusText: string
  contentType: string
  etag?: string | null
  body: string
}

type UploadMessage = UploadResult | { kind: 'progress'; loaded: number; total: number } | { kind: 'error' }

/** Self-contained Blob worker, following upstream file-upload's background carrier. */
function uploadWorker(): void {
  self.onmessage = (event: MessageEvent<{ url: string; file: File; headers?: Record<string, string> }>) => {
    const { url, file, headers } = event.data
    const body = new FormData()
    body.append('file', file)
    const xhr = new XMLHttpRequest()
    xhr.open('POST', url)
    xhr.withCredentials = true
    xhr.setRequestHeader('Accept', 'application/json')
    xhr.setRequestHeader('X-File-Size', String(file.size))
    for (const [name, value] of Object.entries(headers ?? {})) xhr.setRequestHeader(name, value)
    xhr.upload.onprogress = event => {
      if (event.lengthComputable) self.postMessage({ kind: 'progress', loaded: event.loaded, total: event.total })
    }
    xhr.onload = () => { self.postMessage({ kind: 'complete', status: xhr.status, statusText: xhr.statusText,
      contentType: xhr.getResponseHeader('Content-Type') ?? 'application/json', etag: xhr.getResponseHeader('ETag'), body: xhr.responseText }) }
    xhr.onerror = () => { self.postMessage({ kind: 'error' }) }
    xhr.send(body)
  }
}

function backgroundUpload(
  url: string, file: File, signal?: AbortSignal, onProgress?: (loaded: number, total: number) => void,
  headers?: Record<string, string>,
): Promise<Response> | undefined {
  // Small multipart bodies already use asynchronous XHR without worker startup cost.
  if (file.size < 1024 * 1024 || typeof Worker === 'undefined' || typeof URL.createObjectURL !== 'function') return
  if (signal?.aborted) return Promise.reject(signal.reason)
  const script = URL.createObjectURL(new Blob([`(${uploadWorker.toString()})()`], { type: 'text/javascript' }))
  let worker: Worker
  try {
    worker = new Worker(script)
  } catch (workerCreationError) {
    // Browsers that reject Blob workers keep the established XHR carrier.
    URL.revokeObjectURL(script)
    return
  }
  return new Promise((resolve, reject) => {
    const cleanup = (): void => {
      signal?.removeEventListener('abort', abort)
      worker.onmessage = null
      worker.onerror = null
      worker.terminate()
      URL.revokeObjectURL(script)
    }
    const abort = (): void => { cleanup(); reject(signal?.reason ?? new DOMException('Upload cancelled', 'AbortError')) }
    worker.onmessage = (event: MessageEvent<UploadMessage>) => {
      const message = event.data
      if (message.kind === 'progress') {
        onProgress?.(Math.min(file.size, Math.round(message.loaded / message.total * file.size)), file.size)
        return
      }
      cleanup()
      if (message.kind === 'error') { reject(new Error('Upload connection failed')); return }
      try {
        resolve(new Response(message.body || null, { status: message.status, statusText: message.statusText,
          headers: { 'Content-Type': message.contentType, ...(message.etag ? { ETag: message.etag } : {}) } }))
      } catch (error) { reject(error) }
    }
    worker.onerror = () => { cleanup(); reject(new Error('Upload connection failed')) }
    signal?.addEventListener('abort', abort, { once: true })
    try {
      worker.postMessage({ url: new URL(url, location.href).href, file, ...(headers === undefined ? {} : { headers }) })
    } catch (error) { cleanup(); reject(error) }
  })
}

/**
 * Send one browser file with byte progress; callers own admission and response parsing.
 * @param url - same-origin upload endpoint.
 * @param file - original file including its name and media type.
 * @param signal - cancellation for the owning session or upload row.
 * @param onProgress - original-file bytes transferred; completion still waits for the server.
 * @param headers - optional request preconditions, retained by each upload carrier.
 * @returns the server response, including failed HTTP responses.
 */
export function uploadRequest(
  url: string, file: File, signal?: AbortSignal, onProgress?: (loaded: number, total: number) => void,
  headers?: HeadersInit,
): Promise<Response> {
  if (file.size > MAX_UPLOAD_BYTES) {
    return Promise.resolve(new Response(JSON.stringify({ detail: 'File exceeds the 512 MiB upload limit', code: 'file-too-large' }), {
      status: 413, headers: { 'Content-Type': 'application/json' },
    }))
  }
  const extraHeaders = headers === undefined ? undefined : Object.fromEntries(new Headers(headers))
  const background = backgroundUpload(url, file, signal, onProgress, extraHeaders)
  if (background !== undefined) return background
  const body = new FormData()
  body.append('file', file)
  if (onProgress === undefined) {
    return fetch(url, { method: 'POST', credentials: 'same-origin', headers: { Accept: 'application/json', 'X-File-Size': String(file.size), ...extraHeaders },
      body, ...(signal === undefined ? {} : { signal }) })
  }
  return new Promise((resolve, reject) => {
    if (signal?.aborted) { reject(signal.reason); return }
    const xhr = new XMLHttpRequest()
    const cleanup = (): void => { signal?.removeEventListener('abort', abort) }
    const abort = (): void => { xhr.abort() }
    xhr.open('POST', url)
    xhr.withCredentials = true
    xhr.setRequestHeader('Accept', 'application/json')
    xhr.setRequestHeader('X-File-Size', String(file.size))
    for (const [name, value] of Object.entries(extraHeaders ?? {})) xhr.setRequestHeader(name, value)
    xhr.upload.onprogress = event => {
      if (event.lengthComputable) onProgress(Math.min(file.size, Math.round(event.loaded / event.total * file.size)), file.size)
    }
    xhr.onload = () => {
      cleanup()
      resolve(new Response(xhr.responseText || null, { status: xhr.status, statusText: xhr.statusText,
        headers: { 'Content-Type': xhr.getResponseHeader('Content-Type') ?? 'application/json',
          ...(xhr.getResponseHeader('ETag') ? { ETag: xhr.getResponseHeader('ETag')! } : {}) } }))
    }
    xhr.onerror = () => { cleanup(); reject(new Error('Upload connection failed')) }
    xhr.onabort = () => { cleanup(); reject(new DOMException('Upload cancelled', 'AbortError')) }
    signal?.addEventListener('abort', abort, { once: true })
    xhr.send(body)
  })
}
