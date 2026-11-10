/** File-change identities and current-folder choices derived from host facts and the tree. */
import { pathPartsOf, resolveWorkspacePath } from '@deepseek-ai/dsh-util-workspace-path'
import type { FilesTreeState } from './store.ts'
import type { WorkspaceLabel } from './workspace-labels.ts'
import { entryPath } from './entry-path.ts'

/** A readable selection label with its unchanged file address. */
export interface FileChoice { path: string; label: string }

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

interface Alias { path: string; label: string; identity: string; exact?: boolean }
const below = (path: string, parent: string): boolean => path === parent || path.startsWith(parent.endsWith('/') ? parent : `${parent}/`)
const suffix = (path: string, parent: string): string => path.slice(parent.length).replace(/^\//u, '')
const joined = (parent: string, child: string): string => [parent, child].filter(Boolean).join('/')
const internal = /(?:^|\/)(?:\.folders?(?:\/|$)|\.wangh(?:\/|$)|\.conversation-files(?:\/|$)|\.folder-files(?:\/|$))/u

/**
 * Resolve readable history labels and selectable files from the current folder only.
 * @param state - current tree cache, rooted at the immutable Session cwd.
 * @param sharedLabel - localized fallback for records without a known directory title.
 * @param context - existing host binding and localized root title; no catalog requests are made.
 * @returns history labels and folder-relative choices retaining their original addresses.
 */
export function fileChangePaths(state: FilesTreeState, sharedLabel: string, context?: {
  embedded: boolean
  workspace?: WorkspaceLabel | undefined
  rootLabel: string
}): { labelFor: (path: string) => string; choices: (currentPath?: string) => FileChoice[] } {
  const root = normalizedChangePath(state.root, '.')
  const workspace = context?.workspace
  const embedded = context?.embedded === true
  const folder = workspace?.folderId != null
  const rootLabel = context?.rootLabel ?? ''
  const virtual = `${root.replace(/\/$/u, '')}/.folder-files`
  const aliases: Alias[] = []
  const add = (alias: Alias): void => { aliases.push(alias); aliases.sort((a, b) => b.path.length - a.path.length) }
  if (folder) {
    const physical = workspace.folderRoot === null ? undefined : normalizedChangePath(root, workspace.folderRoot)
    if (physical !== undefined) add({ path: physical, label: rootLabel, identity: physical })
    add({ path: virtual, label: rootLabel, identity: physical ?? virtual })
  } else if (!embedded) add({ path: root, label: '', identity: root })
  const match = (path: string): Alias | undefined => aliases.find(alias => alias.exact === true ? path === alias.path
    : below(path, alias.path) && !internal.test(suffix(path, alias.path)))
  const labelFor = (path: string): string => {
    const normalized = normalizedChangePath(root, path)
    const alias = match(normalized)
    if (alias !== undefined) return joined(alias.label, suffix(normalized, alias.path)) || pathPartsOf(normalized).name
    // An unknown source has no confirmed title or folder-relative directory.
    return joined(sharedLabel, pathPartsOf(normalized).name)
  }
  const choiceLabelFor = (path: string): string => {
    const label = labelFor(path)
    return embedded && rootLabel !== '' && match(normalizedChangePath(root, path)) !== undefined
      && label.startsWith(`${rootLabel}/`) ? label.slice(rootLabel.length + 1) : label
  }
  const identity = (path: string): string => {
    const normalized = normalizedChangePath(root, path)
    const alias = match(normalized)
    return alias === undefined ? normalized : joined(alias.identity, suffix(normalized, alias.path))
  }
  const entries = Object.entries(state.levels).flatMap(([parent, level]) => level.kind === 'ready'
    ? level.level.entries.map(entry => ({ parent, entry })) : [])
    .sort((a, b) => a.parent.length - b.parent.length)
  const available: FileChoice[] = []
  for (const { parent, entry } of entries) {
    if (entry.type === 'other') continue
    const path = normalizedChangePath(root, entryPath(state.root, parent, entry))
    // Root listings explicitly identify current-folder conversation aliases, including their title.
    const sourceDirectory = entry.type === 'directory' && (!embedded || workspace !== undefined)
      && parent === state.root && below(path, virtual)
    // A private selection can retain an old folder cwd; only its current listing proves membership.
    const listedPrivateEntry = !folder && (!embedded || workspace !== undefined) && parent === state.root
      && below(path, root) && (!internal.test(suffix(path, root)) || below(path, virtual) && !internal.test(suffix(path, virtual)))
    if (match(path) === undefined && !sourceDirectory && !listedPrivateEntry) continue
    const label = joined(parent === state.root ? rootLabel : labelFor(parent), entry.name)
    const original = entry.absolute_path === undefined ? undefined : normalizedChangePath(root, entry.absolute_path)
    const canonical = original ?? identity(path)
    add({ path, label, identity: canonical, ...(entry.type === 'file' ? { exact: true } : {}) })
    if (original !== undefined) add({ path: original, label, identity: canonical, ...(entry.type === 'file' ? { exact: true } : {}) })
    if (entry.type === 'file') available.push({
      path: entry.absolute_path ?? entryPath(state.root, parent, entry), label: choiceLabelFor(path),
    })
  }
  return { labelFor, choices: (currentPath) => {
    const choices = [...available]
    if (currentPath !== undefined && match(normalizedChangePath(root, currentPath)) !== undefined) {
      const currentIdentity = identity(currentPath)
      const index = choices.findIndex(choice => identity(choice.path) === currentIdentity)
      const choice = { path: currentPath, label: choiceLabelFor(currentPath) }
      if (index < 0) choices.unshift(choice)
      else choices[index] = choice
    }
    return [...new Map(choices.map(choice => [identity(choice.path), choice])).values()]
  } }
}
