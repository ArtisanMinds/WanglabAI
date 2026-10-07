import type { ReactNode } from 'react'
import { FileTypeIcon } from './FileTypeIcon.tsx'
import { ICON_MEDIUM_STROKE, ICON_REGULAR_STROKE } from './icons/index.tsx'
import type { IconProps } from './icons/props.ts'
import {
  BrowseOutlineArtwork, ChatLinesOutlineArtwork, FolderCloseArtwork,
} from './icons/shared-artwork.tsx'

/** Reference domains with distinct composer and transcript glyphs. */
export type ReferenceIconKind = 'session' | 'file' | 'folder'

/** Props shared by inline reference glyphs. */
export interface ReferenceIconProps extends IconProps {
  kind: ReferenceIconKind
  /** File path or name; file references retain their category artwork when supplied. */
  path?: string | undefined
}

interface WeightedReferenceIconProps extends ReferenceIconProps {
  strokeWidth: number
}

/**
 * Render the icon that identifies one inline reference domain.
 * @param props - Reference kind, optional file path, size, and CSS class.
 * @returns The decorative domain SVG, or category-colored artwork for a named file.
 */
function ReferenceIconArtwork({ kind, path, size = 16, className, strokeWidth }: WeightedReferenceIconProps): ReactNode {
  switch (kind) {
    case 'session': return <ChatLinesOutlineArtwork size={size} className={className} strokeWidth={strokeWidth} />
    case 'file': return path === undefined
      ? <BrowseOutlineArtwork size={size} className={className} strokeWidth={strokeWidth} />
      : <FileTypeIcon path={path} size={size} className={className} />
    case 'folder': return <FolderCloseArtwork size={size} className={className} strokeWidth={strokeWidth} />
  }
}

/**
 * Render a regular one-pixel reference icon.
 * @param props - Reference kind, optional file path, size, and class.
 * @returns The regular domain glyph or the file's shared category artwork.
 */
export function ReferenceIconRegular(props: ReferenceIconProps): ReactNode {
  return <ReferenceIconArtwork {...props} strokeWidth={ICON_REGULAR_STROKE} />
}

/**
 * Render a medium 1.3px reference icon.
 * @param props - Reference kind, optional file path, size, and class.
 * @returns The medium domain glyph or the file's shared category artwork.
 */
export function ReferenceIconMedium(props: ReferenceIconProps): ReactNode {
  return <ReferenceIconArtwork {...props} strokeWidth={ICON_MEDIUM_STROKE} />
}
