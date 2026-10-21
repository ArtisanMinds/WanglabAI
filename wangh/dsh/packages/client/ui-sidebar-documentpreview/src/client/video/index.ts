/** Builtin streaming video registration on the existing authorized file media route. */
import type { Context } from '@deepseek-ai/cordis'
import type {} from '../index.ts'
import type { DocumentPreviewDefinition } from '../document/registry.ts'
import { VideoBody, type VideoInjected } from './VideoBody.tsx'
import { createVideoSourceLoader } from './source.ts'
import { en, zh } from './locales.ts'

/** Video implementation identity shared by metadata and its keyed body. */
export const VIDEO_BODY_ID = '@deepseek-ai/dsh-client-ui-sidebar-documentpreview/video'

/** Browser video containers; actual codec support is reported by native playback. */
export const VIDEO_EXTENSIONS = ['mp4', 'm4v', 'webm', 'ogv', 'mov'] as const

/**
 * Describe native video playback without loading complete file bytes.
 * @param title - locale-owned renderer name.
 * @returns builtin renderer metadata.
 */
export function videoBodyDefinition(title: () => string): DocumentPreviewDefinition {
  return { id: VIDEO_BODY_ID, extensions: VIDEO_EXTENSIONS, binaryExtensions: VIDEO_EXTENSIONS,
    priority: 'builtin', title, loading: 'renderer', wrap: false }
}

/**
 * Register video copy, metadata, and an injected source loader with reversible effects.
 * @param ctx - owning plugin context with workspace metadata and document slots.
 */
export function apply(ctx: Context): void {
  const t = ctx.locale.bind('sidebarVideo')
  ctx.effect(() => ctx.locale.register('sidebarVideo', { zh, en }), 'document-video: dictionaries')
  ctx.effect(() => ctx.documentPreviews.register(videoBodyDefinition(() => t('title'))), 'document-video: metadata')
  const loadSource = createVideoSourceLoader(
    (file, signal) => ctx.remote.workspaceFiles.stat(file.sessionId, file.path, signal),
    () => document.baseURI,
    (...args) => fetch(...args),
  )
  ctx.effect(() => ctx.slots.inject('sidebar.right.tab.document', () => ctx.slots.register({
    name: 'sidebar.right.tab.document', key: VIDEO_BODY_ID, locale: 'sidebarVideo',
    inject: (): VideoInjected => ({ loadSource }),
  }, VideoBody)), 'document-video: body')
}
