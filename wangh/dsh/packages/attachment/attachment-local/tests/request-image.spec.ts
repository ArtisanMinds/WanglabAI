import { Context } from '@deepseek-ai/cordis'
import { mkdtemp, readdir, readFile, rm, stat, writeFile } from 'node:fs/promises'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import sharp from 'sharp'
import { afterEach, beforeEach, describe, expect, it } from 'vitest'
import LocalAttachmentStore from '../src/index.ts'

describe('model-request image copies', () => {
  let dshHome: string
  let store: LocalAttachmentStore

  beforeEach(async () => {
    dshHome = await mkdtemp(join(tmpdir(), 'dsh-request-image-'))
    store = new LocalAttachmentStore(new Context(), { dshHome })
  })

  afterEach(async () => {
    await rm(dshHome, { recursive: true, force: true })
  })

  it('fits a large image once, reuses the copy, and preserves the original', async () => {
    const data = await sharp({ create: {
      width: 4000, height: 1000, channels: 3, background: '#2398ab',
    } }).png().toBuffer()
    const ref = await store.saveImage({ data, mediaType: 'image/png' })
    const request = await store.readImageRequest(ref)
    expect(request).toMatchObject({ attachment: ref, width: 2000, height: 500, mediaType: 'image/png' })
    expect(request.data.byteLength).toBeLessThanOrEqual(store.requestImagePolicy.maxBytes)
    expect(request.data.byteLength).toBeLessThanOrEqual(ref.bytes)
    expect(await sharp(request.data).metadata()).toMatchObject({ width: 2000, height: 500 })
    const cacheRoot = join(store.root, 'request-images')
    const [bucket] = await readdir(cacheRoot)
    const [filename] = await readdir(join(cacheRoot, bucket!))
    const cached = join(cacheRoot, bucket!, filename!)
    const before = await stat(cached)
    expect((await store.readImageRequest(ref)).data).toEqual(request.data)
    expect((await stat(cached)).ino).toBe(before.ino)

    await writeFile(cached, 'invalid cached image')
    expect((await store.readImageRequest(ref)).data).toEqual(request.data)
    await rm(cached)
    expect((await store.readImageRequest(ref)).data).toEqual(request.data)
    expect(new Uint8Array(await readFile(cached))).toEqual(request.data)
    const original = await store.readImage(ref)
    expect(original.ref).toMatchObject({ width: 4000, height: 1000 })
    expect(original.data).toEqual(new Uint8Array(data))
  })

  it('passes compliant images through without an additional cache file', async () => {
    const data = await sharp({ create: {
      width: 800, height: 600, channels: 3, background: '#2398ab',
    } }).jpeg().toBuffer()
    const ref = await store.saveImage({ data, mediaType: 'image/jpeg' })
    expect(await store.readImageRequest(ref)).toEqual({
      attachment: ref, data: new Uint8Array(data), mediaType: 'image/jpeg', width: 800, height: 600,
    })
    await expect(stat(join(store.root, 'request-images'))).rejects.toMatchObject({ code: 'ENOENT' })
  })

  it('preserves transparency while resizing', async () => {
    const data = await sharp({ create: {
      width: 4000, height: 1000, channels: 4, background: { r: 0, g: 100, b: 200, alpha: 0.5 },
    } }).png().toBuffer()
    const ref = await store.saveImage({ data, mediaType: 'image/png' })
    const request = await store.readImageRequest(ref)
    expect(await sharp(request.data).metadata()).toMatchObject({ width: 2000, height: 500, hasAlpha: true })
  })

  it('accepts larger originals while keeping the model-request byte limit', async () => {
    const data = await sharp({ create: {
      width: 1400, height: 1400, channels: 3, background: '#2398ab',
    } }).png({ compressionLevel: 0 }).toBuffer()
    expect(data.byteLength).toBeGreaterThan(3.5 * 1024 * 1024)
    expect(data.byteLength).toBeLessThan(10 * 1024 * 1024)
    const ref = await store.saveImage({ data, mediaType: 'image/png' })
    const request = await store.readImageRequest(ref)
    expect(request).toMatchObject({ width: 1400, height: 1400 })
    expect(request.data.byteLength).toBeLessThanOrEqual(3.5 * 1024 * 1024)
    expect(Buffer.from((await store.readImage(ref)).data).equals(data)).toBe(true)
    await expect(store.validateImage({
      data: new Uint8Array(10 * 1024 * 1024 + 1), mediaType: 'image/png',
    })).rejects.toMatchObject({ code: 'IMAGE_TOO_LARGE' })
  })

  it('applies EXIF rotation before fitting the request', async () => {
    const data = await sharp({ create: {
      width: 4000, height: 1000, channels: 3, background: '#2398ab',
    } }).withMetadata({ orientation: 6 }).jpeg().toBuffer()
    const ref = await store.saveImage({ data, mediaType: 'image/jpeg' })
    const request = await store.readImageRequest(ref)
    expect(request).toMatchObject({ width: 500, height: 2000 })
    expect((await sharp(request.data).metadata()).orientation).toBeUndefined()
  })

  it('enforces the encoded request budget without changing stored bytes', async () => {
    store = new LocalAttachmentStore(new Context(), { dshHome, requestImageMaxBytes: 1 })
    const data = await sharp({ create: {
      width: 100, height: 100, channels: 3, background: '#2398ab',
    } }).png().toBuffer()
    const ref = await store.saveImage({ data, mediaType: 'image/png' })
    await expect(store.readImageRequest(ref)).rejects.toMatchObject({ code: 'IMAGE_TOO_LARGE' })
    expect((await store.readImage(ref)).data).toEqual(new Uint8Array(data))
  })

  it('honors cancellation before request preparation', async () => {
    const data = await sharp({ create: {
      width: 1, height: 1, channels: 3, background: '#2398ab',
    } }).png().toBuffer()
    const ref = await store.saveImage({ data, mediaType: 'image/png' })
    const controller = new AbortController()
    const reason = new Error('cancelled')
    controller.abort(reason)
    await expect(store.readImageRequest(ref, controller.signal)).rejects.toBe(reason)
  })
})
