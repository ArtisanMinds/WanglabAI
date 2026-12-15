/** Compose the Web Executor Browser frame with the native controller. */
import type { BrowserPage, BrowserPageOptions } from '../browser/BrowserPage.ts'
import { IframeImpl } from '../browser/IframeImpl.ts'
import { ExecutorPresentation } from './ExecutorPresentation.ts'

export function createExecutorPage(options: BrowserPageOptions): BrowserPage {
  const presentation = new ExecutorPresentation({
    loaded: revision => frame.handleLoaded(revision),
    failed: revision => frame.handleLoadFailed(revision),
    remounted: () => frame.reload(),
    mode: (mode, target) => frame.handleMode(mode, target),
    chrome: (target, back, forward, error) => frame.handleChrome(target, back, forward, error),
  })
  const frame = new IframeImpl(options, presentation, false)
  return { frame, presentation }
}
