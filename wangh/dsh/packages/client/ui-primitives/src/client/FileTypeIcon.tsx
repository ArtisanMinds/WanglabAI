/** Category artwork and detailed code icons for file presentation. */
import type { ReactNode } from 'react'
import clsx from 'clsx'
import { CodeFileIcon } from './CodeFileIcon.tsx'
import { isCodeFileType } from './code-file-types.ts'
import { classifyFileType } from './file-type-classification.ts'
import type { FileTypeKind, FileTypeProjectContext } from './file-type-classification.ts'
import { TRADITIONAL_FILE_ARTWORK } from './traditional-file-artwork.ts'
import type { IconProps } from './icons/props.ts'
import css from './FileTypeIcon.module.css'

export { classifyFileType, fileExtension } from './file-type-classification.ts'
export type { CodeFileType, FileType, FileTypeKind, FileTypeProjectContext } from './file-type-classification.ts'

/** Props for {@link FileTypeIcon}: either a path to classify or an already resolved kind. */
export type FileTypeIconProps = IconProps & (
  | {
    /** File path or name to classify. */
    readonly path: string
    /** Optional project-file snapshot for context-sensitive code icons such as Flutter. */
    readonly context?: FileTypeProjectContext | undefined
  }
  | {
    /** Explicit category for callers that already resolved the file type. */
    readonly kind: FileTypeKind
  }
)

/**
 * Render a decorative file-type glyph for a path or an explicitly resolved kind.
 * @param props - Path or kind selection, optional project context, size, and CSS class.
 * @returns The category-colored SVG; the caller owns the accessible name and may override
 * the color through `--dsh-file-type-icon-color`.
 */
export function FileTypeIcon(props: FileTypeIconProps): ReactNode {
  const { size = 28, className } = props
  const resolvedType = 'path' in props
    ? classifyFileType(props.path, props.context)
    : props.kind
  if (isCodeFileType(resolvedType)) return <CodeFileIcon type={resolvedType} size={size} className={className} />
  const artwork = TRADITIONAL_FILE_ARTWORK[resolvedType]
  return (
    <svg
      width={size}
      height={size}
      className={clsx(css.icon, css[resolvedType], className)}
      viewBox={artwork.viewBox}
      fill="none"
      xmlns="http://www.w3.org/2000/svg"
      aria-hidden
      dangerouslySetInnerHTML={{ __html: artwork.body }}
    />
  )
}
