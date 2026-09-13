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

/** Read one dropped file-system entry into upload items; directories
 *  recurse, prefixing their name onto every descendant's relative path. */
async function itemsFromEntry(entry: FileSystemEntry, prefix: string): Promise<UploadItem[]> {
  if (entry.isFile) {
    const file = await new Promise<File>((resolve, reject) => {
      ;(entry as FileSystemFileEntry).file(resolve, reject)
    })
    const rel = sanitizeRelativePath(prefix + file.name)
    return rel === undefined ? [] : [{ file, relativePath: rel }]
  }
  if (entry.isDirectory) {
    const reader = (entry as FileSystemDirectoryEntry).createReader()
    const entries: FileSystemEntry[] = []
    // readEntries returns one BATCH per call; drain until an empty batch.
    for (;;) {
      const batch = await new Promise<FileSystemEntry[]>((resolve, reject) => {
        reader.readEntries(resolve, reject)
      })
      if (batch.length === 0) break
      entries.push(...batch)
    }
    const nested = await Promise.all(entries.map(child => itemsFromEntry(child, `${prefix}${entry.name}/`)))
    return nested.flat()
  }
  return []
}

/**
 * Collect a drag-drop payload. Dropped folders do NOT surface in
 * `dataTransfer.files` — they arrive as directory items, so entries are
 * captured via `webkitGetAsEntry` and traversed (draining readEntries
 * batches), keeping each nested file's relative path. MUST be invoked
 * synchronously from the drop handler: the dataTransfer enters protected
 * mode once the event dispatch ends, while the captured entry handles stay
 * readable asynchronously. Falls back to the flat file list when the entry
 * API is unavailable; unreadable entries reject so the caller reports the failure.
 */
export async function uploadItemsFromDrop(data: DataTransfer | undefined): Promise<UploadItem[]> {
  if (data === undefined) return []
  // Synchronous section: capture every entry handle before returning.
  const entries = [...(data.items ?? [])]
    .map(item => (item.kind === 'file' && typeof item.webkitGetAsEntry === 'function' ? item.webkitGetAsEntry() : null))
    .filter((entry): entry is FileSystemEntry => entry !== null)
  if (entries.length === 0) return uploadItemsFromFiles(data.files)
  const nested = await Promise.all(entries.map(entry => itemsFromEntry(entry, '')))
  return nested.flat()
}


/** Keep each uploaded file under its selected target while preserving its folder path. */
export function uploadDirectory(base: string, relativePath: string): string {
  const path = sanitizeRelativePath(relativePath)
  if (path === undefined) throw new Error('Invalid upload path')
  const normalized = path.replaceAll('\\', '/')
  const slash = normalized.lastIndexOf('/')
  return slash < 0 ? base : `${base.replace(/[\\\\/]+$/, '')}/${normalized.slice(0, slash)}`
}
