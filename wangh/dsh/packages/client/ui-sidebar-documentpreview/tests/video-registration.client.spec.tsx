// @vitest-environment jsdom
/** Native video metadata and keyed body use the production registration lifecycle. */
import { afterEach, expect, it } from 'vitest'
import { SlotTestRuntime } from '@deepseek-ai/dsh-client-test-runtime'
import { LocaleRuntime } from '@deepseek-ai/dsh-client-locale/client'
import { DocumentPreviewRegistry } from '../src/client/document/registry.ts'
import { documentTabInfoFactory } from '../src/client/document/contract.ts'
import { apply, VIDEO_BODY_ID, VIDEO_EXTENSIONS } from '../src/client/video/index.ts'
import { VideoBody } from '../src/client/video/VideoBody.tsx'

let runtime: SlotTestRuntime | undefined
afterEach(async () => { await runtime?.dispose(); runtime = undefined })

it('registers native video without complete-byte reads and disposes all contributions', async () => {
  const rt = await SlotTestRuntime.create()
  runtime = rt
  const locale = new LocaleRuntime(rt.ctx)
  rt.ctx.provide('locale', locale)
  rt.slots.installLocale(locale)
  const registry = new DocumentPreviewRegistry()
  rt.ctx.provide('documentPreviews', registry)
  const feature = await rt.mount({ inject: ['slots', 'locale', 'documentPreviews', 'remote'], apply })
  for (const suffix of VIDEO_EXTENSIONS) expect(registry.candidates(`VIDEO.${suffix}`)[0]).toMatchObject({
    id: VIDEO_BODY_ID, loading: 'renderer', binaryExtensions: VIDEO_EXTENSIONS, wrap: false,
  })
  expect(rt.slots.entries('sidebar.right.tab.document')).toEqual([])
  await rt.declare({ 'sidebar.right.tab.document': {
    kind: 'keyed', scope: 'session', inject: { hooks: { tabInfo: documentTabInfoFactory } },
  } })
  expect(rt.slots.entries('sidebar.right.tab.document')[0]).toMatchObject({
    options: { key: VIDEO_BODY_ID }, locale: 'sidebarVideo', component: VideoBody,
  })
  await feature.dispose()
  expect(registry.getSnapshot()).toEqual([])
  expect(rt.slots.entries('sidebar.right.tab.document')).toEqual([])
  expect(locale.bind('sidebarVideo')('title')).toBe('title')
})
