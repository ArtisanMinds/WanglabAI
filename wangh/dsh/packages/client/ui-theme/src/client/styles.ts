/** Theme CSS is compiled into module resources; DPR presentation follows the plugin lifetime. */
import type { Context } from '@deepseek-ai/cordis'
import { dshEmbedded } from '@deepseek-ai/dsh-client-connection/embed'
import embedded from '../styles/embedded.css?inline'
import '../styles/base.css'
import '../styles/corner-shape.css'
import '../styles/design-platform.css'
import '../styles/focus.css'
import '../styles/onboarding.css'
import '../styles/scrollbar.css'
import '../styles/gradient-shadow-text.css'
import '../styles/shiki.css'

const HAIRLINE_WIDTH = '--dsh-hairline-width'

/**
 * Publish the current document's DPR-aware stroke width for the theme plugin lifetime.
 * @param ctx - Owning plugin context.
 */
export function installThemeStyles(ctx: Context): void {
  if (typeof document === 'undefined') return
  if (dshEmbedded()) ctx.effect(() => {
    const tag = document.createElement('style')
    tag.dataset.plugin = '@deepseek-ai/dsh-client-ui-theme'
    tag.dataset.pluginCss = '@deepseek-ai/dsh-client-ui-theme/embedded.css'
    tag.textContent = embedded
    document.head.appendChild(tag)
    return () => { tag.remove() }
  }, 'ui-theme: embedded stylesheet')
  const view = document.defaultView
  if (view !== null) ctx.effect(() => {
    const root = document.documentElement
    const previousWidth = root.style.getPropertyValue(HAIRLINE_WIDTH)
    const previousPriority = root.style.getPropertyPriority(HAIRLINE_WIDTH)
    const matchMedia = typeof view.matchMedia === 'function' ? view.matchMedia.bind(view) : undefined
    let resolution: MediaQueryList | undefined
    const updateStroke = (): void => {
      // Positive borders round down to whole device pixels, with a one-pixel minimum.
      const dpr = view.devicePixelRatio
      const width = Math.max(1, Math.floor(0.5 * dpr)) / dpr
      root.style.setProperty(HAIRLINE_WIDTH, `${width}px`)
      resolution?.removeEventListener('change', updateStroke)
      resolution = matchMedia?.(`(resolution: ${dpr}dppx)`)
      resolution?.addEventListener('change', updateStroke)
    }
    updateStroke()
    return () => {
      resolution?.removeEventListener('change', updateStroke)
      if (previousWidth === '') root.style.removeProperty(HAIRLINE_WIDTH)
      else root.style.setProperty(HAIRLINE_WIDTH, previousWidth, previousPriority)
    }
  }, 'ui-theme: DPR-aware hairline width')
}
