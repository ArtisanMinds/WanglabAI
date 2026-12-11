/** File glyphs shared by attachments, file panels, previews, and inline links. */
import type { ReactNode } from 'react'
import type { IconProps } from './icons/props.ts'
import { IconGlobeOutlineRegular, IconGlobeOutlineMedium } from './icons/index.tsx'
import { siteGlyph } from './SiteGlyph.tsx'
import { fileGlyphs, fileIconForPath, type FileIconKind } from './file-icons.ts'

/** URL destinations and file categories supported by the shared icon catalog. */
export type LinkIconKind = FileIconKind | 'url' | 'other'

/** Shared sizing and file classification for a link glyph. */
export interface LinkIconProps extends IconProps {
  kind: LinkIconKind
  /** URL destination for bundled site marks. */
  href?: string | undefined
}

/** Resolve a path using the shared file-extension catalog. */
export function classifyLinkPath(path: string): LinkIconKind {
  return fileIconForPath(path)
}

/** Render a bundled file glyph; it never fetches file contents or metadata. */
export function LinkIcon({ kind, href, size = 14, className }: LinkIconProps): ReactNode {
  if (kind === 'url') return siteGlyph({ href, size, className }) ?? <IconGlobeOutlineRegular size={size} className={className} />
  const glyph = fileGlyphs[kind === 'other' ? 'document' : kind]
  return <svg width={size} height={size} className={className} viewBox={glyph.viewBox}
    fill="none" aria-hidden="true" dangerouslySetInnerHTML={{ __html: glyph.body }} />
}

/** Shared file artwork for the current medium icon seat. */
export function LinkIconMedium({ kind, href, size = 14, className }: LinkIconProps): ReactNode {
  if (kind === 'url') return siteGlyph({ href, size, className }) ?? <IconGlobeOutlineMedium size={size} className={className} />
  return <LinkIcon kind={kind} size={size} className={className} />
}

/** Shared file artwork for the current regular icon seat. */
export const LinkIconRegular = LinkIcon
