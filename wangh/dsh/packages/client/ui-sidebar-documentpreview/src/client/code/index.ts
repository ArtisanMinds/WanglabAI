/** Code preview metadata and body registered through the public document extension points. */
import type { Context } from '@deepseek-ai/cordis'
import { CODE_HIGHLIGHT_EXTENSIONS, rememberWorkspaceEdit } from '@deepseek-ai/dsh-client-ui-primitives'
import type {} from '../index.ts'
import { CodeBody } from './CodeBody.tsx'
import { en, ja, es, fr, de, ru, pt, zh } from './locales.ts'

export const CODE_BODY_ID = '@deepseek-ai/dsh-client-ui-sidebar-documentpreview/code'
const ID = CODE_BODY_ID
const NS = 'sidebarCodePreview'

/** @param ctx - owning plugin context. Register localized metadata and the matching keyed document body. */
export function apply(ctx: Context): void {
  ctx.effect(() => ctx.locale.register(NS, { zh, en, ja, es, fr, de, ru, pt }))
  const t = ctx.locale.bind(NS)
  ctx.effect(() => ctx.documentPreviews.register({
    id: ID,
    extensions: CODE_HIGHLIGHT_EXTENSIONS,
    priority: 'builtin',
    title: () => t('title'),
    loading: 'text-pages',
    wrap: true,
    sourceLines: true,
  }))
  ctx.effect(() => ctx.slots.inject('sidebar.right.tab.document', () => ctx.slots.register(
    { name: 'sidebar.right.tab.document', key: ID, locale: NS, inject: () => {
      const host = globalThis as { __DSH_EMBEDDED__?: boolean; __DSH_READ_ONLY__?: boolean; __DSH_STORAGE_NAMESPACE__?: string }
      if (host.__DSH_EMBEDDED__ !== true || host.__DSH_READ_ONLY__ === true) return {}
      const base = new URL(document.baseURI)
      const namespace = host.__DSH_STORAGE_NAMESPACE__
      const editKey = `wanglab.workspace-edits.${namespace}:${base.pathname}`
      return { saveFile: async (path: string, text: string, previousText: string): Promise<void> => {
        if (document.baseURI !== base.href || host.__DSH_STORAGE_NAMESPACE__ !== namespace) throw new Error(t('failed'))
        const response = await fetch(new URL('_wangh/workspace/write', base), {
          method: 'POST', credentials: 'same-origin', headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ path, content: text }),
        })
        if (!response.ok) throw new Error(t('failed'))
        if (document.baseURI === base.href && host.__DSH_STORAGE_NAMESPACE__ === namespace) rememberWorkspaceEdit(editKey, path, previousText, text)
      } }
    } }, CodeBody,
  )))
}
