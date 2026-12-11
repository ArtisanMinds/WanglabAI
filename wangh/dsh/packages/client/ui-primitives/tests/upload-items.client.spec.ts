// @vitest-environment jsdom
import { describe, expect, it } from 'vitest'
import { uploadDirectory, uploadItemsFromDrop } from '../src/client/upload-items.ts'

function entry(name: string): FileSystemEntry {
  return { name, isFile: true, isDirectory: false, file: (resolve: (file: File) => void) => resolve(new File([name], name)) } as FileSystemFileEntry
}
function directory(name: string, children: FileSystemEntry[]): FileSystemEntry {
  return { name, isFile: false, isDirectory: true, createReader: () => {
    let consumed = false
    return { readEntries: (resolve: (entries: FileSystemEntry[]) => void) => { resolve(consumed ? [] : children); consumed = true } }
  } } as FileSystemDirectoryEntry
}
function transfer(children: FileSystemEntry[]): DataTransfer {
  return Object.assign({} as DataTransfer, { items: children.map(value => ({ kind: 'file', webkitGetAsEntry: () => value })) })
}
describe('bounded folder collection', () => {
  it('retains nested paths on the original File for the composer', async () => {
    const items = await uploadItemsFromDrop(transfer([directory('folder', [entry('first.txt'), directory('child', [entry('second.txt')])])]))
    expect(items.map(item => [item.relativePath, item.file.webkitRelativePath])).toEqual([
      ['folder/first.txt', 'folder/first.txt'], ['folder/child/second.txt', 'folder/child/second.txt'],
    ])
  })
  it('stops before collecting the rest of an oversized folder', async () => {
    const items = await uploadItemsFromDrop(transfer([directory('folder', Array.from({ length: 100 }, (_, index) => entry(`${index}.txt`)))]), { maxFiles: 21 })
    expect(items).toHaveLength(21)
    expect(items.at(-1)?.relativePath).toBe('folder/20.txt')
  })
  it('abandons traversal when the attachment view ends', async () => {
    const controller = new AbortController(); controller.abort()
    await expect(uploadItemsFromDrop(transfer([entry('file.txt')]), { signal: controller.signal })).rejects.toThrow()
  })
})

describe('folder upload targets', () => {
  it.each([
    ['.', 'photo.png', '.'],
    ['.', 'folder/photo.png', 'folder'],
    ['.', 'folder/child/photo.png', 'folder/child'],
    ['docs', 'folder/child/photo.png', 'docs/folder/child'],
    ['docs/', 'folder/photo.png', 'docs/folder'],
  ])('places %s + %s under %s, never "./…"', (base, relativePath, expected) => {
    expect(uploadDirectory(base, relativePath)).toBe(expected)
  })
})
