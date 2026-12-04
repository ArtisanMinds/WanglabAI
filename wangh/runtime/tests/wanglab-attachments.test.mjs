import { createHmac } from 'node:crypto'
import { readFileSync } from 'node:fs'
import { join } from 'node:path'
import assert from 'node:assert/strict'
import { test } from 'node:test'
import { Context } from '@deepseek-ai/cordis'
import { applyEntryPatches, parseEntryYaml } from '@deepseek-ai/cordis-plugin-include'
import WanglabAttachmentStore from '../wanglab-attachments.mjs'

test('the deployed patch mounts the historical attachment and Executor spill providers', () => {
    const patches = parseEntryYaml(readFileSync(new URL('../wanglab.patch.yml', import.meta.url), 'utf8'))
    const originals = ['attachment-local', 'spill-local', 'remote-connection', 'ui-connector-account'].map(id => ({ id, name: `@deepseek-ai/dsh-${id}` }))
    const { data: entries } = applyEntryPatches(originals, patches, () => {})
    assert(entries.filter(entry => originals.some(original => original.id === entry.id)).every(entry => entry.disabled))
    assert.equal(entries.find(entry => entry.id === 'wanglab-attachments').name, '/opt/wangh/wanglab-attachments.mjs')
    assert.equal(entries.find(entry => entry.id === 'wanglab-executor-spill').name, '/opt/wangh/wanglab-executor-spill.mjs')
})

function environment(t) {
  const original = { secret: process.env.AGENT_RUNTIME_SECRET, gateway: process.env.AGENT_HARNESS_GATEWAY_URL }
  process.env.AGENT_RUNTIME_SECRET = 'fixture-secret'
  process.env.AGENT_HARNESS_GATEWAY_URL = 'http://webui:8080'
  t.after(() => {
    for (const [key, value] of [['AGENT_RUNTIME_SECRET', original.secret], ['AGENT_HARNESS_GATEWAY_URL', original.gateway]]) {
      if (value === undefined) delete process.env[key]
      else process.env[key] = value
    }
  })
}

test('reads the owned original through the runtime gateway without saving a second image', async t => {
    environment(t)
    const request = t.mock.method(globalThis, 'fetch', async () => new Response(new Uint8Array([1, 2, 3]), {
      headers: { 'content-type': 'image/png' },
    }))
    const ctx = new Context()
    await ctx.plugin(WanglabAttachmentStore, {})
    t.after(() => ctx.fiber.dispose())
    const store = ctx.attachments
    const save = t.mock.method(store, 'saveImage')
    const ref = { attachmentId: 'openwebui:owner:input', mediaType: 'image/png', bytes: 3, width: 1, height: 1 }
    const signal = new AbortController().signal
    assert.deepEqual(await store.readImage(ref, signal), { ref, data: new Uint8Array([1, 2, 3]) })
    assert.equal(store.imageHostPath(ref), undefined)
    assert.equal(String(request.mock.calls[0].arguments[0]), 'http://webui:8080/api/v1/wanglab/dsh/internal/history/images/owner/input')
    assert.deepEqual(request.mock.calls[0].arguments[1], {
      headers: { authorization: `Bearer ${createHmac('sha256', 'fixture-secret').update('wanglab-agent-runtime-v1').digest('hex')}` },
      signal,
    })
    assert.equal(save.mock.callCount(), 0)
    assert.equal(request.mock.callCount(), 1)
})

test('reports missing originals without writing a replacement', async t => {
    environment(t)
    t.mock.method(globalThis, 'fetch', async () => new Response('', { status: 404 }))
    const store = new WanglabAttachmentStore(new Context(), {})
    await assert.rejects(store.readImage({ attachmentId: 'openwebui:owner:missing' }), { code: 'ATTACHMENT_NOT_FOUND' })
})

test('does not turn imported history references into local attachment paths', () => {
    const store = new WanglabAttachmentStore(new Context(), {})
    const legacy = {
      attachmentId: 'openwebui:owner:input', mediaType: 'image/png', bytes: 3, width: 1, height: 1,
    }
    assert.equal(store.imageHostPath(legacy), undefined)

    const digest = 'a'.repeat(64)
    const nativePath = store.imageHostPath({
      attachmentId: `sha256:${digest}`, mediaType: 'image/png', bytes: 3, width: 1, height: 1,
    })
    assert.equal(nativePath, join(store.root, 'objects', 'aa', digest))
    assert.throws(
      () => store.imageHostPath({ ...legacy, attachmentId: 'openwebui:owner' }),
      { code: 'INVALID_ATTACHMENT_REF' },
    )
    assert.throws(
      () => store.imageHostPath({ ...legacy, attachmentId: 'sha256:invalid' }),
      { code: 'INVALID_ATTACHMENT_REF' },
    )
})
