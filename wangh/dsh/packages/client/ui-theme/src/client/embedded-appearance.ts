/** OpenWebUI appearance preferences for the resident same-origin frame. */
import type { Context } from '@deepseek-ai/cordis'
import { dshEmbedded } from '@deepseek-ai/dsh-client-connection/embed'
import type { ThemeRuntime } from './index.ts'

/**
 * Apply host preferences for this plugin's lifetime without reloading a session.
 * @param ctx - owning plugin context.
 * @param theme - theme service consumed by the existing DOM presenter.
 */
export function installEmbeddedAppearance(ctx: Context, theme: ThemeRuntime): void {
  if (typeof window === 'undefined' || !dshEmbedded() || window.parent === window) return
  ctx.effect(() => {
    const root = document.documentElement
    const receive = (event: MessageEvent): void => {
      if (event.origin !== window.location.origin || event.source !== window.parent
        || typeof event.data !== 'object' || event.data === null) return
      const { type, theme: preference, textScale, highContrastMode, backgroundImageUrl } = event.data as Record<string, unknown>
      if (type !== 'wangh:dsh:preferences'
        || (preference !== 'system' && preference !== 'light'
          && preference !== 'dark' && preference !== 'oled-dark')
        || typeof textScale !== 'number' || !Number.isFinite(textScale)
        || textScale < 1 || textScale > 1.5) return
      root.toggleAttribute('data-wangh-oled', preference === 'oled-dark')
      root.toggleAttribute('data-wangh-high-contrast', highContrastMode === true)
      root.style.setProperty('--app-text-scale', String(textScale))
      if (typeof backgroundImageUrl === 'string' && backgroundImageUrl !== '') {
        root.style.setProperty('--wangh-background-image', `url(${JSON.stringify(backgroundImageUrl)})`)
        root.setAttribute('data-wangh-background', '')
      } else {
        root.style.removeProperty('--wangh-background-image')
        root.removeAttribute('data-wangh-background')
      }
      theme.setEmbeddedPreference(preference === 'system' || preference === 'light' ? preference : 'dark', textScale)
    }
    window.addEventListener('message', receive)
    window.parent.postMessage({ type: 'wangh:dsh:preferences-request' }, window.location.origin)
    return () => {
      window.removeEventListener('message', receive)
      root.style.removeProperty('--app-text-scale')
      root.removeAttribute('data-wangh-oled')
      root.removeAttribute('data-wangh-high-contrast')
      root.style.removeProperty('--wangh-background-image')
      root.removeAttribute('data-wangh-background')
    }
  }, 'ui-theme: embedded appearance')
}
