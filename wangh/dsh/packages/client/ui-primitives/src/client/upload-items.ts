// Folder collection adapted from DSH-better-sidebar (MIT; see SIDEBAR_LICENSE.md).
/** One pending file: the browser File plus the workspace-relative target path. */
export interface UploadItem {
  file: File
  relativePath: string
}

/** Sanitize a relative target: absolute paths, traversal, and empty segments
 *  are rejected (the host enforces the same rules with a 400). */
function sanitizeRelativePath(rel: string): string | undefined {
  if (rel === '' || /^(?:[\\/]|[A-Za-z]:)/.test(rel) || rel.includes('\0')) return undefined
  if (rel.split(/[\\/]/).some((s) => s === '' || s === '.' || s === '..')) return undefined
  return rel
}

/** The picker's relative path: webkitRelativePath when present, else the name. */
function relativePathOf(file: File): string | undefined {
  return sanitizeRelativePath(file.webkitRelativePath || file.name || '')
}

/** Collect a picker selection (webkitdirectory folders carry relative paths). */
export function uploadItemsFromFiles(files: FileList | readonly File[]): UploadItem[] {
  const items: UploadItem[] = []
  for (const file of files) {
    const rel = relativePathOf(file)
    if (rel !== undefined) items.push({ file, relativePath: rel })
  }
  return items
}

/** Collect a drop in source order, stopping once the caller's intake cap is reached. */
export async function uploadItemsFromDrop(data: DataTransfer | undefined, options: {
  maxFiles?: number; signal?: AbortSignal
} = {}): Promise<UploadItem[]> {
  if (data === undefined) return []
  // Capture handles before the browser protects DataTransfer after event dispatch.
  const entries = [...(data.items ?? [])]
    .map(item => item.kind === 'file' && typeof item.webkitGetAsEntry === 'function' ? item.webkitGetAsEntry() : null)
    .filter((entry): entry is FileSystemEntry => entry !== null)
  const limit = options.maxFiles ?? Infinity
  if (entries.length === 0) return uploadItemsFromFiles(data.files).slice(0, limit)
  const items: UploadItem[] = []
  const visit = async (entry: FileSystemEntry, prefix: string): Promise<void> => {
    options.signal?.throwIfAborted()
    if (items.length >= limit) return
    if (entry.isFile) {
      const file = await new Promise<File>((resolve, reject) => { (entry as FileSystemFileEntry).file(resolve, reject) })
      options.signal?.throwIfAborted()
      const path = sanitizeRelativePath(prefix + file.name)
      if (path !== undefined) {
        Object.defineProperty(file, 'webkitRelativePath', { value: path, configurable: true })
        items.push({ file, relativePath: path })
      }
    } else if (entry.isDirectory) {
      const reader = (entry as FileSystemDirectoryEntry).createReader()
      while (items.length < limit) {
        options.signal?.throwIfAborted()
        const batch = await new Promise<FileSystemEntry[]>((resolve, reject) => { reader.readEntries(resolve, reject) })
        if (batch.length === 0) break
        for (const child of batch) {
          await visit(child, `${prefix}${entry.name}/`)
          if (items.length >= limit) break
        }
      }
    }
  }
  for (const entry of entries) {
    await visit(entry, '')
    if (items.length >= limit) break
  }
  return items
}

/**
 * Keep each uploaded file under its selected target while preserving its folder path.
 * The workspace root is `.`; a nested target never starts with `./`, which the host rejects.
 */
export function uploadDirectory(base: string, relativePath: string): string {
  const path = sanitizeRelativePath(relativePath)
  if (path === undefined) throw new Error('Invalid upload path')
  const normalized = path.replaceAll('\\', '/')
  const slash = normalized.lastIndexOf('/')
  if (slash < 0) return base
  const parent = base.replace(/[\\/]+$/, '')
  const folder = normalized.slice(0, slash)
  return parent === '' || parent === '.' ? folder : `${parent}/${folder}`
}
