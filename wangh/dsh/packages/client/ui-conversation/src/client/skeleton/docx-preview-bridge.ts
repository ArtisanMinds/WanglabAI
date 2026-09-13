/** Same-origin, file-scoped DOCX rendering bridge to the embedding WangH shell. */

export const DOCX_PREVIEW_REQUEST = 'wangh:dsh:docx-preview-request'
/** Parent-to-frame message type carrying a completed DOCX preview. */
export const DOCX_PREVIEW_RESULT = 'wangh:dsh:docx-preview-result'

const MAX_HTML_LENGTH = 20 * 1024 * 1024
const MAX_IMAGE_BYTES = 20 * 1024 * 1024
let requestSerial = 0

/** Correlation fields shared by one preview request and its result. */
export interface DocxPreviewAddress {
  requestId: string
  sessionId: string
  path: string
}

/** Validated success or failure returned by the WangH shell preview host. */
export type DocxPreviewResult =
  | (DocxPreviewAddress & { ok: true; html: string; images: { mediaType: string; buffer: ArrayBuffer }[] })
  | (DocxPreviewAddress & { ok: false; code: string })

function nextRequestId(): string {
  if (typeof crypto.randomUUID === 'function') return `docx:${crypto.randomUUID()}`
  requestSerial += 1
  return `docx:${Date.now().toString(36)}:${requestSerial.toString(36)}`
}

function decodeBase64(content: string): ArrayBuffer {
  const raw = atob(content)
  const bytes = new Uint8Array(raw.length)
  for (let index = 0; index < raw.length; index++) bytes[index] = raw.charCodeAt(index)
  return bytes.buffer
}

/**
 * Transfer one DOCX to the same-origin parent without loading Mammoth in DSH.
 * @param input - session, workspace, file path or cache filename, optional cache id, and base64 DOCX content.
 * @returns correlation and same-origin parent data used to validate the result.
 */
export function requestDocxPreview(input: {
  sessionId: string
  workspaceRoot: string
  attachmentId?: string
  path: string
  content: string
}): { address: DocxPreviewAddress; parent: Window; origin: string } {
  if (window.parent === window || window.location.origin === 'null') {
    throw new Error('DOCX preview host is unavailable')
  }
  const address = {
    requestId: nextRequestId(),
    sessionId: input.sessionId,
    path: input.path,
  }
  const buffer = decodeBase64(input.content)
  window.parent.postMessage({
    type: DOCX_PREVIEW_REQUEST,
    ...address,
    workspaceRoot: input.workspaceRoot,
    ...(input.attachmentId === undefined ? {} : { attachmentId: input.attachmentId }),
    buffer,
  }, window.location.origin, [buffer])
  return { address, parent: window.parent, origin: window.location.origin }
}

/**
 * Accept only the response correlated to the active file request.
 * @param event - candidate parent-window message.
 * @param expected - active request correlation fields.
 * @param parent - parent window that received the request.
 * @param origin - expected same origin.
 * @returns a validated preview result, or null for unrelated or malformed messages.
 */
export function docxPreviewResult(
  event: Pick<MessageEvent, 'origin' | 'source' | 'data'>,
  expected: DocxPreviewAddress,
  parent: Window,
  origin: string,
): DocxPreviewResult | null {
  if (event.origin !== origin || event.source !== parent) return null
  if (typeof event.data !== 'object' || event.data === null) return null
  const data = event.data as Record<string, unknown>
  if (
    data.type !== DOCX_PREVIEW_RESULT
    || data.requestId !== expected.requestId
    || data.sessionId !== expected.sessionId
    || data.path !== expected.path
  ) return null
  if (data.ok === false && typeof data.code === 'string') {
    return { ...expected, ok: false, code: data.code }
  }
  if (data.ok !== true || typeof data.html !== 'string' || data.html.length > MAX_HTML_LENGTH) return null
  if (!Array.isArray(data.images) || data.images.length > 512) return null
  const images: { mediaType: string; buffer: ArrayBuffer }[] = []
  let imageBytes = 0
  for (const image of data.images as unknown[]) {
    if (typeof image !== 'object' || image === null) return null
    const value = image as Record<string, unknown>
    if (typeof value.mediaType !== 'string' || !/^image\/[a-z0-9.+-]+$/iu.test(value.mediaType)
      || !(value.buffer instanceof ArrayBuffer)) return null
    imageBytes += value.buffer.byteLength
    if (imageBytes > MAX_IMAGE_BYTES) return null
    images.push({ mediaType: value.mediaType, buffer: value.buffer })
  }
  return { ...expected, ok: true, html: data.html, images }
}

/**
 * Create document-local image URLs for a validated preview.
 * @param result - sanitized HTML and transferred image bytes from the parent.
 * @returns HTML for the viewer and the disposer for every image URL.
 */
export function materializeDocxPreview(result: Extract<DocxPreviewResult, { ok: true }>): {
  html: string
  release: () => void
} {
  const document = new DOMParser().parseFromString(result.html, 'text/html')
  const urls = new Map<number, string>()
  for (const image of document.querySelectorAll('img')) {
    const index = /^#wangh-docx-image-(\d+)$/u.exec(image.getAttribute('src') ?? '')?.[1]
    if (index === undefined) continue
    const resource = result.images[Number(index)]
    if (resource === undefined) { image.remove(); continue }
    let url = urls.get(Number(index))
    if (url === undefined) {
      url = URL.createObjectURL(new Blob([resource.buffer], { type: resource.mediaType }))
      urls.set(Number(index), url)
    }
    image.src = url
    image.loading = 'lazy'
    image.decoding = 'async'
  }
  return {
    html: document.body.innerHTML,
    release: () => { for (const url of urls.values()) URL.revokeObjectURL(url) },
  }
}
