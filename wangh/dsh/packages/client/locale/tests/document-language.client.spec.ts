// @vitest-environment jsdom
/**
 * `<html lang>` tracks the active locale.
 *
 * The served markup declares one language, but the resolved locale may differ
 * (browser detection, or a stored Host preference adopted after activation),
 * and it changes again whenever the user switches. Assistive technology and
 * browser features read this attribute, so a stale value misreports the
 * document language rather than merely looking untidy.
 */
import { afterEach, beforeEach, describe, expect, it, onTestFinished, vi } from 'vitest'
import { Context } from '@deepseek-ai/cordis'
import { SlotRegistry } from '@deepseek-ai/dsh-client-ui-renderer/client'
import { apply as settingsApply, inject as settingsInject } from '@deepseek-ai/dsh-client-ui-settings/client'
import { TestRemote } from '@deepseek-ai/dsh-client-test-runtime'
import { apply, inject } from '@deepseek-ai/dsh-client-locale/client'
import type { LocaleRuntime } from '@deepseek-ai/dsh-client-locale/client'
import { LOCALE_SETTINGS_NAMESPACE, LocaleSettingsSchema } from '../src/locale-settings.ts'

/** Boot the plugin over a stub Host settings document. */
async function bench(preference?: string) {
  const ctx = new Context()
  onTestFinished(() => ctx.fiber.dispose())
  await ctx.plugin(SlotRegistry).await()
  let stored = preference
  let revision = 0
  const namespace = () => ({
    ns: LOCALE_SETTINGS_NAMESPACE,
    schema: LocaleSettingsSchema.toJSON(),
    value: stored === undefined ? {} : { preference: stored },
    autoGenerate: true, applies: 'live' as const,
    secrets: [],
    revision,
  })
  const describeRpc = vi.fn(async () => ({
    ok: true as const,
    value: { writable: true, hasDocument: true, namespaces: [namespace()] },
  }))
  const mutate = vi.fn(async (_ns: string, ops: { value: string }[]) => {
    stored = ops[0]!.value
    revision += 1
    return { ok: true as const, value: namespace() }
  })
  // The settings transport and the forwarded-event port the plugin injects.
  new TestRemote(ctx, { settings: { describe: describeRpc, mutate } })
  await ctx.plugin({ inject: [...settingsInject], apply: settingsApply }).await()
  await ctx.plugin({ inject: [...inject], apply }).await()
  return { ctx, mutate, locale: ctx.get('locale') as LocaleRuntime }
}

const langOf = (): string => document.documentElement.lang

describe('document language', () => {
  beforeEach(() => {
    // The served markup declares the product default; the plugin must not
    // depend on that value already being correct.
    document.documentElement.lang = 'en'
    Object.defineProperty(navigator, 'languages', { value: ['zh-CN'], configurable: true })
    Object.defineProperty(navigator, 'language', { value: 'zh-CN', configurable: true })
  })

  afterEach(() => {
    vi.unstubAllGlobals()
    vi.restoreAllMocks()
    window.history.replaceState(null, '', '/')
    // navigator properties are installed with defineProperty above, so they
    // are removed the same way; nothing here goes through vi.stubGlobal.
    const own = navigator as unknown as Record<string, unknown>
    delete own.languages
    delete own.language
  })

  it('adopts embedded language on the existing LocaleRuntime without replacing drafts or persisting Host settings', async () => {
    const parent = document.createElement('iframe')
    document.body.append(parent)
    const hostWindow = parent.contentWindow!
    vi.spyOn(window, 'parent', 'get').mockReturnValue(hostWindow)
    vi.stubGlobal('__DSH_EMBEDDED__', true)
    window.history.replaceState(null, '', '/?locale=en')
    const { ctx, locale, mutate } = await bench('zh')
    const draft = document.createElement('textarea')
    draft.value = 'An unsent draft'
    document.body.append(draft)
    const send = (value: unknown, origin = window.location.origin, source: Window = hostWindow): void => {
      window.dispatchEvent(new MessageEvent('message', {
        origin, source, data: { type: 'wangh:dsh:preferences', locale: value },
      }))
    }
    try {
      expect(locale.getSnapshot().active).toBe('en')
      expect(langOf()).toBe('en')
      send('zh', 'https://other.example')
      send('zh', window.location.origin, window)
      send('fr')
      expect(langOf()).toBe('en')
      send('zh')
      expect(ctx.get('locale')).toBe(locale)
      expect(langOf()).toBe('zh-CN')
      expect(locale.bind('settings.locale')('language.title')).toBe('语言')
      expect(draft.isConnected).toBe(true)
      expect(draft.value).toBe('An unsent draft')
      send('en')
      expect(langOf()).toBe('en')
      expect(locale.bind('settings.locale')('language.title')).toBe('Language')
      expect(mutate).not.toHaveBeenCalled()
      await ctx.fiber.dispose()
      send('zh')
      expect(locale.getSnapshot().active).toBe('en')
    } finally {
      draft.remove()
      parent.remove()
    }
  })

  it('seeds Chinese from the embedded document query before the first render', async () => {
    const parent = document.createElement('iframe')
    document.body.append(parent)
    vi.spyOn(window, 'parent', 'get').mockReturnValue(parent.contentWindow!)
    vi.stubGlobal('__DSH_EMBEDDED__', true)
    Object.defineProperty(navigator, 'languages', { value: ['en-US'], configurable: true })
    Object.defineProperty(navigator, 'language', { value: 'en-US', configurable: true })
    window.history.replaceState(null, '', '/?locale=zh')
    try {
      const { locale, mutate } = await bench('en')
      expect(locale.getSnapshot().active).toBe('zh')
      expect(langOf()).toBe('zh-CN')
      expect(mutate).not.toHaveBeenCalled()
    } finally {
      parent.remove()
    }
  })

  it('states the resolved locale at activation, not the value the markup shipped', async () => {
    // A Chinese browser resolves zh even though the markup said en.
    const { locale } = await bench()
    expect(locale.getLocale().active).toBe('zh')
    expect(langOf()).toBe('zh-CN')
  })

  it('follows a locale switch in both directions with BCP 47 tags', async () => {
    const { locale } = await bench()
    expect(langOf()).toBe('zh-CN')
    locale.setLocale('en')
    // `en` needs no region; `zh` names its script variant, which bare `zh`
    // leaves ambiguous for pronunciation and font selection.
    expect(langOf()).toBe('en')
    locale.setLocale('zh')
    expect(langOf()).toBe('zh-CN')
  })

  it('follows an explicit Host preference that overrides browser detection', async () => {
    // Stored preference wins over the zh browser pinned above.
    const { locale } = await bench('en')
    await vi.waitFor(() => { expect(locale.getLocale().active).toBe('en') })
    await vi.waitFor(() => { expect(langOf()).toBe('en') })
  })

  it('uses an external locale definition for the document language', async () => {
    const { locale } = await bench()
    locale.addLanguage({ id: 'pt-BR', label: 'Português', fallback: 'en' })
    locale.setLocale('pt-BR')
    expect(langOf()).toBe('pt-BR')
  })

  it('does not rewrite the document language for catalog changes with the same active locale', async () => {
    const { locale } = await bench()
    const observer = new MutationObserver(() => {})
    observer.observe(document.documentElement, { attributes: true, attributeFilter: ['lang'] })
    try {
      const remove = locale.addLanguage({ id: 'it', label: 'Italiano', fallback: 'en' })
      expect(observer.takeRecords()).toHaveLength(0)
      remove()
      expect(observer.takeRecords()).toHaveLength(0)
      locale.setLocale('en')
      expect(observer.takeRecords()).toHaveLength(1)
      expect(langOf()).toBe('en')
    } finally {
      observer.disconnect()
    }
  })
})
