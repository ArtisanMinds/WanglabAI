/** Display names and virtual file-tree addresses remain independent. */
import type { WorkspaceDirectoryEntry } from '@deepseek-ai/dsh-api-workspace-files/types'

/**
 * Join one child address with the directory's stable tree key.
 * @param parent - absolute directory key.
 * @param name - child name or workspace-relative address.
 * @returns the absolute tree key.
 */
export function childPath(parent: string, name: string): string {
  return `${parent.replace(/[/\\]+$/, '')}/${name}`
}

/**
 * Resolve the backend's explicit virtual address before its display name.
 * @param root - immutable Session working directory used by resource addresses.
 * @param parent - listed directory key.
 * @param entry - listed child.
 * @returns the child key used for listing, previews, and file operations.
 */
export function entryPath(root: string, parent: string, entry: WorkspaceDirectoryEntry): string {
  return entry.path === undefined ? childPath(parent, entry.name) : childPath(root, entry.path)
}
