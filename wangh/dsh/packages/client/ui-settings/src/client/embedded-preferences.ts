/** Same-origin OpenWebUI preferences; shared Host settings never own these values. */
import { createSnapshotStore } from '@deepseek-ai/dsh-client-store'
import type { Context } from '@deepseek-ai/cordis'
import type { ConfigForms } from './config-form.ts'

export interface EmbeddedPreferences {
  /** The embedding editor handles project file links instead of the workspace preview. */
  openFilesInHost: boolean
  ctrlEnterToSend: boolean
  largeTextAsFile: boolean
  pastedTextCharacterLimit: number
  wrapCodeBlocks: boolean
  collapseCodeBlocks: boolean
  renderCodeBlocks: boolean
  expandDetails: boolean
  renderMarkdownInPreviews: boolean
  pinnedModels: readonly string[]
  modelOrder: readonly string[]
}

/** Store factory used only by the settings service that owns its lifetime. */
export function createEmbeddedPreferences() {
  return createSnapshotStore<EmbeddedPreferences>({ openFilesInHost: false, ctrlEnterToSend: false,
    largeTextAsFile: true, pastedTextCharacterLimit: 512, wrapCodeBlocks: false,
    collapseCodeBlocks: false, renderCodeBlocks: false, expandDetails: false,
    renderMarkdownInPreviews: true,
    pinnedModels: [], modelOrder: [] })
}

/** Bind one preference listener for every embedded feature consumer. */
export function installEmbeddedPreferences(ctx: Context, forms: ConfigForms): void {
  if (typeof window === 'undefined' || window.parent === window
    || (globalThis as { __DSH_EMBEDDED__?: boolean }).__DSH_EMBEDDED__ !== true) return
  const acceptLocale = (value: unknown): void => {
    if (value === 'zh' || value === 'en') forms.acceptEmbedded('locale', { preference: value })
  }
  acceptLocale(new URL(window.location.href).searchParams.get('locale'))
  ctx.effect(() => {
    const receive = (event: MessageEvent): void => {
      if (event.origin !== window.location.origin || event.source !== window.parent
        || typeof event.data !== 'object' || event.data === null) return
      const data = event.data as Record<string, unknown>
      if (data.type !== 'wangh:dsh:preferences') return
      acceptLocale(data.locale)
      forms.embeddedPreferences.update((draft) => {
        for (const key of ['openFilesInHost', 'ctrlEnterToSend', 'largeTextAsFile', 'wrapCodeBlocks',
          'collapseCodeBlocks', 'renderCodeBlocks', 'expandDetails', 'renderMarkdownInPreviews'] as const) {
          if (typeof data[key] === 'boolean') draft[key] = data[key]
        }
        if (typeof data.pastedTextCharacterLimit === 'number' && Number.isSafeInteger(data.pastedTextCharacterLimit)
          && data.pastedTextCharacterLimit >= 1 && data.pastedTextCharacterLimit <= 1000000) {
          draft.pastedTextCharacterLimit = data.pastedTextCharacterLimit
        }
        for (const key of ['pinnedModels', 'modelOrder'] as const) {
          const value = data[key]
          if (Array.isArray(value) && value.every((item): item is string => typeof item === 'string')) draft[key] = [...value]
        }
      })
      const width = data.chatWidth ?? (data.widescreenMode === true ? 'full' : 'standard')
      if (width === 'full') document.documentElement.style.setProperty('--dsh-chat-user-width', 'calc(100% - 32px)')
      else if (width === 'wide') document.documentElement.style.setProperty('--dsh-chat-user-width', 'max(748px, 80%)')
      else if (width === 'standard') document.documentElement.style.removeProperty('--dsh-chat-user-width')
      if (data.busyEnterBehavior === 'queue' || data.busyEnterBehavior === 'steer') {
        forms.acceptEmbedded('ui-conversation', { busyEnter: data.busyEnterBehavior })
      }
      const modes = {
        compact: 'compact', standard: 'standard', detailed: 'detailed', normal: 'standard', full: 'detailed', verbose: 'verbose',
      } as const
      const mode = typeof data.transcriptView === 'string' && Object.hasOwn(modes, data.transcriptView)
        ? modes[data.transcriptView as keyof typeof modes] : 'compact'
      forms.acceptEmbedded('ui-chat', { transcriptView: mode, performanceUsage: 'detailed', linkOpening: 'new-tab' })
    }
    window.addEventListener('message', receive)
    window.parent.postMessage({ type: 'wangh:dsh:preferences-request' }, window.location.origin)
    return () => { window.removeEventListener('message', receive) }
  }, 'ui-settings: embedded user preferences')
}
