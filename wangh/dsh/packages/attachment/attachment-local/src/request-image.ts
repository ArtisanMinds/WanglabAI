/** Cached request-image adaptation, based on the upstream attachment-local request-image encoder. */

import { createHash, randomUUID } from 'node:crypto'
import { mkdir, readFile, rename, rm, writeFile } from 'node:fs/promises'
import { dirname, join } from 'node:path'
import sharp from 'sharp'
import { AttachmentError } from '@deepseek-ai/dsh-attachment'
import type { RequestImageAttachment, StoredImageAttachment } from '@deepseek-ai/dsh-attachment'
import { probeImage } from './image.ts'

/** Model-request bounds; the stored original has separate admission limits. */
export interface RequestImagePolicy {
  maxDimension: number
  maxBytes: number
}

const TRANSFORM_VERSION = 'wanglab-request-image-v1'
const ENCODING_QUALITIES = [85, 75, 60] as const

function requestImage(attachment: StoredImageAttachment, data: Uint8Array, image: {
  mediaType: RequestImageAttachment['mediaType']
  width: number
  height: number
}): RequestImageAttachment {
  return { attachment: attachment.ref, data, ...image }
}

async function cachedImage(
  path: string,
  attachment: StoredImageAttachment,
  policy: RequestImagePolicy,
  signal?: AbortSignal,
): Promise<RequestImageAttachment | undefined> {
  try {
    const data = new Uint8Array(await readFile(path, { signal }))
    if (data.byteLength > policy.maxBytes) return undefined
    const metadata = await probeImage(data)
    if (Math.max(metadata.width, metadata.height) > policy.maxDimension) return undefined
    return requestImage(attachment, data, metadata)
  } catch (error: unknown) {
    signal?.throwIfAborted()
    if ((error as NodeJS.ErrnoException | null)?.code === 'ENOENT' || error instanceof AttachmentError) {
      return undefined
    }
    throw error
  }
}

/**
 * Reuse or generate a bounded model-request image without changing the original object.
 * @param root - attachment storage root containing the regenerable request-images cache.
 * @param attachment - digest-verified original bytes and metadata.
 * @param policy - resolved per-side and encoded-byte limits.
 * @param signal - optional cancellation before and after native image processing.
 * @returns request image with its unchanged original reference.
 */
export async function readRequestImageFile(
  root: string,
  attachment: StoredImageAttachment,
  policy: RequestImagePolicy,
  signal?: AbortSignal,
): Promise<RequestImageAttachment> {
  signal?.throwIfAborted()
  for (const limit of [policy.maxDimension, policy.maxBytes]) {
    if (!Number.isSafeInteger(limit) || limit <= 0) throw new Error('Invalid request-image limit')
  }
  const { width, height, mediaType } = attachment.ref
  if (Math.max(width, height) <= policy.maxDimension && attachment.data.byteLength <= policy.maxBytes) {
    return requestImage(attachment, attachment.data, { width, height, mediaType })
  }
  // Request-wide offloading counts original sizes, so a prepared copy cannot grow.
  const requestPolicy = { ...policy, maxBytes: Math.min(policy.maxBytes, attachment.data.byteLength) }
  const hash = createHash('sha256').update(JSON.stringify({
    version: TRANSFORM_VERSION, attachment: attachment.ref.attachmentId, ...requestPolicy,
  })).digest('hex')
  const path = join(root, 'request-images', hash.slice(0, 2), hash)
  const cached = await cachedImage(path, attachment, requestPolicy, signal)
  if (cached !== undefined) return cached

  const original = sharp(attachment.data, { failOn: 'error', limitInputPixels: false })
  const metadata = await original.metadata()
  const prepared = original.rotate().toColourspace('srgb').resize({
    width: policy.maxDimension, height: policy.maxDimension, fit: 'inside', withoutEnlargement: true,
  })
  // Preserve lossless line art when it fits, then use the upstream quality ladder.
  const encoders = [
    () => prepared.clone().png(),
    ...ENCODING_QUALITIES.map(quality => () => metadata.hasAlpha
      ? prepared.clone().webp({ quality, effort: 0 })
      : prepared.clone().jpeg({ quality })),
  ]
  for (const encode of encoders) {
    signal?.throwIfAborted()
    const { data, info } = await encode().toBuffer({ resolveWithObject: true })
    signal?.throwIfAborted()
    if (data.byteLength > requestPolicy.maxBytes) continue
    const result = requestImage(attachment, new Uint8Array(data), {
      mediaType: info.format === 'png' ? 'image/png' : info.format === 'webp' ? 'image/webp' : 'image/jpeg',
      width: info.width, height: info.height,
    })
    await mkdir(dirname(path), { recursive: true, mode: 0o700 })
    const temporary = `${path}.${randomUUID()}.tmp`
    try {
      await writeFile(temporary, result.data, { mode: 0o600, flag: 'wx', signal })
      await rename(temporary, path)
    } finally {
      await rm(temporary, { force: true })
    }
    return result
  }
  throw new AttachmentError('Image could not fit the model request byte limit.', 'IMAGE_TOO_LARGE')
}
