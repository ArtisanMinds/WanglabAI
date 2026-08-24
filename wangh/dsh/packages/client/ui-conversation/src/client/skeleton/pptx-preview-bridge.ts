/** Same-origin, file-scoped PPTX rendering bridge to the embedding WangH shell. */

export const PPTX_PREVIEW_REQUEST = 'wangh:dsh:pptx-preview-request'
export const PPTX_PREVIEW_RESULT = 'wangh:dsh:pptx-preview-result'

const MAX_SLIDES = 500
let requestSerial = 0

export interface PptxPreviewAddress {
  requestId: string
  sessionId: string
  path: string
}

export type PptxPreviewResult =
  | (PptxPreviewAddress & { ok: true; slides: string[]; width: number; height: number })
  | (PptxPreviewAddress & { ok: false; code: string })

function nextRequestId(): string {
  if (typeof crypto.randomUUID === 'function') return `pptx:${crypto.randomUUID()}`
  requestSerial += 1
  return `pptx:${Date.now().toString(36)}:${requestSerial.toString(36)}`
}

function decodeBase64(content: string): ArrayBuffer {
  const raw = atob(content)
  const bytes = new Uint8Array(raw.length)
  for (let index = 0; index < raw.length; index++) bytes[index] = raw.charCodeAt(index)
  return bytes.buffer
}

/** Transfer one PPTX to the same-origin parent without adding JSZip to the DSH bundle. */
export function requestPptxPreview(input: {
  sessionId: string
  workspaceRoot: string
  path: string
  content: string
}): { address: PptxPreviewAddress; parent: Window; origin: string } {
  if (window.parent === window || window.location.origin === 'null') {
    throw new Error('PPTX preview host is unavailable')
  }
  const address = {
    requestId: nextRequestId(),
    sessionId: input.sessionId,
    path: input.path,
  }
  const buffer = decodeBase64(input.content)
  window.parent.postMessage({
    type: PPTX_PREVIEW_REQUEST,
    ...address,
    workspaceRoot: input.workspaceRoot,
    buffer,
  }, window.location.origin, [buffer])
  return { address, parent: window.parent, origin: window.location.origin }
}

/** Accept only the response correlated to the active file request. */
export function pptxPreviewResult(
  event: Pick<MessageEvent, 'origin' | 'source' | 'data'>,
  expected: PptxPreviewAddress,
  parent: Window,
  origin: string,
): PptxPreviewResult | null {
  if (event.origin !== origin || event.source !== parent) return null
  if (typeof event.data !== 'object' || event.data === null) return null
  const data = event.data as Record<string, unknown>
  if (
    data.type !== PPTX_PREVIEW_RESULT
    || data.requestId !== expected.requestId
    || data.sessionId !== expected.sessionId
    || data.path !== expected.path
  ) return null
  if (data.ok === false && typeof data.code === 'string') {
    return { ...expected, ok: false, code: data.code }
  }
  if (
    data.ok !== true
    || !Array.isArray(data.slides)
    || data.slides.length === 0
    || data.slides.length > MAX_SLIDES
    || !data.slides.every(slide => (
      typeof slide === 'string' && slide.startsWith('data:image/png;base64,')
    ))
    || typeof data.width !== 'number'
    || !Number.isFinite(data.width)
    || data.width <= 0
    || typeof data.height !== 'number'
    || !Number.isFinite(data.height)
    || data.height <= 0
  ) return null
  return {
    ...expected,
    ok: true,
    slides: data.slides as string[],
    width: data.width,
    height: data.height,
  }
}
