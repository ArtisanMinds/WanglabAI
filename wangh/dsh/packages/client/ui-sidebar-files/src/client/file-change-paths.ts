/** File-change identity and display labels derived from the existing tree cache. */
import { pathPartsOf, relativizeToCwd, resolveWorkspacePath } from '@deepseek-ai/dsh-util-workspace-path'
import type { FilesTabState } from './store.ts'
import { entryPath } from './entry-path.ts'

/**
 * Resolve equivalent journal path spellings without changing display labels.
 * @param root - Session working directory.
 * @param path - absolute or relative mutation target.
 * @returns a normalized absolute path with portable separators.
 */
export function normalizedChangePath(root: string, path: string): string {
  const resolved = resolveWorkspacePath(root, path).replace(/\\/g, '/')
  const prefix = resolved.match(/^(?:[A-Za-z]:\/|\/\/[^/]+\/[^/]+\/?|\/)/u)?.[0] ?? ''
  const segments: string[] = []
  for (const part of resolved.slice(prefix.length).split('/')) {
    if (part === '' || part === '.') continue
    if (part === '..' && segments.length > 0 && segments.at(-1) !== '..') segments.pop()
    else if (part !== '..' || prefix === '') segments.push(part)
  }
  return `${prefix}${segments.join('/')}` || '.'
}

/**
 * Reuse loaded directory titles for both virtual and original file paths.
 * @param state - existing file-tree cache.
 * @param sharedLabel - localized fallback for unlisted shared storage directories.
 * @returns display-only path resolver; callers retain the original file address.
 */
export function changePathLabel(state: FilesTabState, sharedLabel: string): (path: string) => string {
  const root = normalizedChangePath(state.root, '.')
  const aliases: { path: string; label: string }[] = []
  const directories = Object.entries(state.levels).flatMap(([parent, level]) => level.kind === 'ready'
    ? level.level.entries.filter(entry => entry.type === 'directory').map(entry => ({ parent, entry })) : [])
    .sort((a, b) => a.parent.length - b.parent.length)
  const display = (path: string): string => {
    const normalized = normalizedChangePath(state.root, path)
    const alias = aliases.find(value => normalized === value.path || normalized.startsWith(`${value.path}/`))
    const label = alias === undefined ? relativizeToCwd(normalized, root) : `${alias.label}${normalized.slice(alias.path.length)}`
    // Storage identities remain in addresses; an unavailable catalog title is never guessed.
    return label.replace(/(?:^|\/)(?:\.folder-files\/\.conversation-files|\.folders?)\/[^/]+/gu, `/${sharedLabel}`)
      .replace(/(?:^|\/)\.folder-files(?=\/|$)/gu, `/${sharedLabel}`)
      .replace(/(?:^|\/)\.conversation-files\/[^/]+/gu, `/${sharedLabel}`).replace(/^\//u, '')
  }
  for (const { parent, entry } of directories) {
    const path = normalizedChangePath(state.root, entryPath(state.root, parent, entry))
    const parentLabel = display(parent)
    const label = parentLabel === root || parent === state.root ? entry.name : `${parentLabel}/${entry.name}`
    aliases.push({ path, label })
    if (entry.absolute_path !== undefined) aliases.push({ path: normalizedChangePath(state.root, entry.absolute_path), label })
    aliases.sort((a, b) => b.path.length - a.path.length)
  }
  return path => display(path) || pathPartsOf(path).name
}
