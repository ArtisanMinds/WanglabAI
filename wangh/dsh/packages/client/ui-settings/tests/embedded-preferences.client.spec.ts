// @vitest-environment jsdom
/** Resident embedded preferences are accepted only from the current same-origin parent. */
import { Context } from '@deepseek-ai/cordis'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { createEmbeddedPreferences, installEmbeddedPreferences } from '../src/client/embedded-preferences.ts'

let dispose: (() => Promise<void>) | undefined
let parentFrame: HTMLIFrameElement | undefined
afterEach(async () => {
  await dispose?.()
  dispose = undefined
  vi.restoreAllMocks()
  vi.unstubAllGlobals()
  parentFrame?.remove()
  parentFrame = undefined
})

async function embedded() {
  parentFrame = document.createElement('iframe')
  document.body.append(parentFrame)
  const parent = parentFrame.contentWindow
  if (parent === null) throw new Error('The embedded preference frame has no Window')
  vi.spyOn(parent, 'postMessage').mockImplementation(() => {})
  vi.spyOn(window, 'parent', 'get').mockReturnValue(parent)
  vi.stubGlobal('__DSH_EMBEDDED__', true)
  const forms = { embeddedPreferences: createEmbeddedPreferences(), acceptEmbedded: vi.fn() }
  const ctx = new Context()
  const fiber = ctx.plugin({ apply: ctx => { installEmbeddedPreferences(ctx, forms as never) } })
  await fiber.await()
  dispose = async () => { await fiber.dispose() }
  const receive = (data: unknown, origin = window.location.origin, source: MessageEventSource = parent) => {
    window.dispatchEvent(new MessageEvent('message', { data, origin, source }))
  }
  return { forms, parent, receive }
}

describe('embedded display preferences', () => {
  it('requests the saved preferences and accepts every display choice without Host writes', async () => {
    const h = await embedded()
    expect(h.parent.postMessage).toHaveBeenCalledWith({ type: 'wangh:dsh:preferences-request' }, window.location.origin)
    const initial = h.forms.embeddedPreferences.getSnapshot()
    expect(initial.renderMarkdownInPreviews).toBe(true)
    h.receive({ type: 'wangh:dsh:preferences', transcriptView: 'compact', openFilesInHost: true, wrapCodeBlocks: true,
      renderCodeBlocks: true, collapseCodeBlocks: true, expandDetails: true, renderMarkdownInPreviews: false })
    expect(h.forms.embeddedPreferences.getSnapshot()).toMatchObject({
      openFilesInHost: true, wrapCodeBlocks: true, renderCodeBlocks: true, collapseCodeBlocks: true, expandDetails: true,
      renderMarkdownInPreviews: false,
    })
    expect(h.forms.acceptEmbedded).toHaveBeenLastCalledWith('ui-chat', {
      transcriptView: 'compact', performanceUsage: 'detailed', linkOpening: 'new-tab',
    })
    h.receive({ type: 'wangh:dsh:preferences', transcriptView: 'normal', openFilesInHost: false, wrapCodeBlocks: false,
      renderCodeBlocks: false, collapseCodeBlocks: false, expandDetails: false, renderMarkdownInPreviews: true })
    expect(h.forms.embeddedPreferences.getSnapshot()).toEqual(initial)
    expect(h.forms.acceptEmbedded).toHaveBeenLastCalledWith('ui-chat', {
      transcriptView: 'standard', performanceUsage: 'detailed', linkOpening: 'new-tab',
    })
     for (const [sent, mode] of [['detailed', 'detailed'], ['standard', 'standard'], [undefined, 'compact']] as const) {
      h.receive({ type: 'wangh:dsh:preferences', transcriptView: sent })
      expect(h.forms.acceptEmbedded).toHaveBeenLastCalledWith('ui-chat', {
        transcriptView: mode, performanceUsage: 'detailed', linkOpening: 'new-tab',
      })
    }
  })

  it('retains accepted values when a field is missing or invalid and ignores unrelated senders', async () => {
    const h = await embedded()
    h.receive({ type: 'wangh:dsh:preferences', expandDetails: true, renderMarkdownInPreviews: false })
    const accepted = h.forms.embeddedPreferences.getSnapshot()
    const change = { type: 'wangh:dsh:preferences', expandDetails: false, renderMarkdownInPreviews: true }
    h.receive(change, 'https://unrelated.test')
    h.receive(change, window.location.origin, window)
    h.receive({ ...change, type: 'another-message' })
    h.receive(null)
    expect(h.forms.embeddedPreferences.getSnapshot()).toEqual(accepted)
    h.receive({ type: 'wangh:dsh:preferences', expandDetails: 'false', renderMarkdownInPreviews: null })
    expect(h.forms.embeddedPreferences.getSnapshot()).toEqual(accepted)
    await dispose?.()
    h.receive(change)
    expect(h.forms.embeddedPreferences.getSnapshot()).toEqual(accepted)
  })

  it('does not install the bridge outside an embedded document', () => {
    const ctx = new Context()
    const add = vi.spyOn(window, 'addEventListener')
    const forms = { embeddedPreferences: createEmbeddedPreferences(), acceptEmbedded: vi.fn() }
    installEmbeddedPreferences(ctx, forms as never)
    expect(add).not.toHaveBeenCalled()
    expect(forms.acceptEmbedded).not.toHaveBeenCalled()
  })
})
