import { formatQuoteText } from '@deepseek-ai/dsh-client-ui-primitives/client'
import type { ReferenceInsert } from '../contract/draft-editor.ts'

/** Reference source reserved for paper passages supplied by the embedding Host. */
export const LIBRARY_PASSAGE_SOURCE = 'library-passage'

interface HostLibraryPassage {
  readonly paperId: string
  readonly filename: string
  readonly page: number
  readonly endPage: number
  readonly label: string
  readonly text: string
  readonly translated: boolean
  readonly regionId?: string
  readonly documentId?: string
}

/** Host context insertion is separate from submit and preserves the user's draft. */
export interface HostDraftInsertion {
  readonly type: 'wangh:dsh:insert-draft'
  readonly sessionId: string
  readonly requestId: string
  readonly text: string
  /** One PNG or JPEG the host attaches like a pasted image, e.g. a Library region capture. */
  readonly image?: { readonly name: string; readonly dataUrl: string }
  readonly passage?: HostLibraryPassage
  readonly file?: File
}

const IMAGE_DATA_URL = /^data:image\/(?:png|jpeg);base64,[A-Za-z0-9+/]+=*$/
const MAX_IMAGE_DATA_URL = 28 * 1024 * 1024

function hostImage(value: unknown): HostDraftInsertion['image'] | null | undefined {
  if (value === undefined) return undefined
  if (typeof value !== 'object' || value === null) return null
  const { name, dataUrl } = value as Record<string, unknown>
  if (typeof name !== 'string' || name.trim() === '' || name.length > 200
    || typeof dataUrl !== 'string' || dataUrl.length > MAX_IMAGE_DATA_URL || !IMAGE_DATA_URL.test(dataUrl)) return null
  return { name: name.trim(), dataUrl }
}

function hostPassage(value: unknown): HostLibraryPassage | null | undefined {
  if (value === undefined) return undefined
  if (typeof value !== 'object' || value === null) return null
  const { paperId, filename, page, endPage, label, text, translated, regionId, documentId } = value as Record<string, unknown>
  if (typeof paperId !== 'string' || !/^[\w-]{1,128}$/u.test(paperId)
    || typeof filename !== 'string' || !filename.trim() || /[\r\n]/u.test(filename) || filename.length > 512
    || typeof page !== 'number' || !Number.isSafeInteger(page) || page < 1
    || typeof endPage !== 'number' || !Number.isSafeInteger(endPage) || endPage < page
    || typeof label !== 'string' || !label.trim() || /[\r\n]/u.test(label) || label.length > 200
    || typeof text !== 'string' || text.length > 1024 * 1024
    || (regionId !== undefined && (typeof regionId !== 'string' || !regionId.trim() || regionId.length > 512))
    || (documentId !== undefined && (typeof documentId !== 'string' || documentId.length > 512))
    || typeof translated !== 'boolean') return null
  return { paperId, filename, page, endPage, label, text, translated,
    ...(regionId === undefined ? {} : { regionId }), ...(documentId === undefined ? {} : { documentId }) }
}

/** @param passage - validated Library evidence. @returns an atomic draft chip carrying its full submission text. */
export function hostPassageReference(passage: HostLibraryPassage): ReferenceInsert {
  const { paperId, filename, page, endPage, label, text, translated } = passage
  const pages = page === endPage ? `p. ${page}` : `pp. ${page}-${endPage}`
  const source = filename.replace(/[\\\[\]`*_<>&]/gu, '\\$&')
  const params = new URLSearchParams({ page: String(page) })
  if (passage.regionId) params.set('region', passage.regionId)
  if (passage.documentId) params.set('document', passage.documentId)
  const citation = `[${source} (${pages})](/library/papers/${paperId}?${params})`
  const passageLabel = passage.regionId ? label : translated ? 'Translated passage' : 'Selected passage'
  const evidence = text.trim() ? `\n\n${formatQuoteText(text)}` : ''
  return { source: LIBRARY_PASSAGE_SOURCE, ref: `${passageLabel} from ${citation}${evidence}\n\n`,
    label, clipboardText: `@${label}` }
}

/** @param value - cross-frame message. @returns a bounded insertion request, if addressed to this bridge. */
export function hostDraftInsertion(value: unknown): HostDraftInsertion | undefined {
  if (typeof value !== 'object' || value === null) return undefined
  const data = value as Record<string, unknown>
  const image = hostImage(data.image)
  const passage = hostPassage(data.passage)
  const file = data.file
  if (data.type !== 'wangh:dsh:insert-draft' || typeof data.sessionId !== 'string'
    || typeof data.requestId !== 'string' || data.requestId.length > 128
    || typeof data.text !== 'string' || data.text.length > 32_000 || image === null || passage === null
    || (file !== undefined && (!(file instanceof File) || file.type !== 'text/plain' || file.size > 2 * 1024 * 1024
      || !file.name.trim() || file.name.length > 255 || /[\r\n]/u.test(file.name) || data.text !== '' || image !== undefined || passage !== undefined))
    || (passage !== undefined && (data.text.trim() !== '' || (!passage.text.trim() && image === undefined)))
    || (data.text.trim() === '' && image === undefined && passage === undefined && file === undefined)) return undefined
  return { type: data.type, sessionId: data.sessionId, requestId: data.requestId, text: data.text,
    ...(image === undefined ? {} : { image }), ...(passage === undefined ? {} : { passage }),
    ...(file === undefined ? {} : { file }) }
}

/** @param image - validated host image. @returns the image as an attachable browser file. */
export function hostImageFile(image: NonNullable<HostDraftInsertion['image']>): File {
  const [header = '', payload = ''] = image.dataUrl.split(',', 2)
  const type = header.slice('data:'.length, header.indexOf(';'))
  const binary = atob(payload)
  const bytes = new Uint8Array(binary.length)
  for (let index = 0; index < binary.length; index += 1) bytes[index] = binary.charCodeAt(index)
  return new File([bytes], image.name, { type })
}

/** @param draft - current user draft. @param text - context to append. @returns insertion text keeping existing content intact. */
export function appendedDraftContext(draft: string, text: string): string {
  return `${draft.trim() ? '\n\n' : ''}${text}\n\n`
}
