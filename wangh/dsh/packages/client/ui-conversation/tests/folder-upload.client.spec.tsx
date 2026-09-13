// @vitest-environment jsdom
import { afterEach, describe, expect, it, vi } from 'vitest'
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { makeTranslate } from '@deepseek-ai/dsh-client-test-runtime'
import { zh as commonZh } from '@deepseek-ai/dsh-client-locale/src/locales/zh.ts'
import type { SessionId } from '@deepseek-ai/dsh-client-runtime/client'
import { WorkspaceFilePanel } from '../src/client/skeleton/WorkspaceFilePanel.tsx'
import { uploadDirectory, uploadItemsFromDrop, uploadItemsFromFiles } from '../src/client/skeleton/upload-items.ts'
import { zh } from '../src/client/locales.ts'

afterEach(cleanup)
const t = makeTranslate(zh, commonZh)

describe('folder upload and references', () => {
  it('keeps picker hierarchy under the selected target and rejects traversal', () => {
    const file = new File(['notes'], 'notes.txt')
    Object.defineProperty(file, 'webkitRelativePath', { value: 'project/docs/notes.txt' })
    expect(uploadItemsFromFiles([file])).toEqual([{ file, relativePath: 'project/docs/notes.txt' }])
    expect(uploadDirectory('/workspace', 'project/docs/notes.txt')).toBe('/workspace/project/docs')
    expect(uploadDirectory('/workspace', 'project\\docs\\notes.txt')).toBe('/workspace/project/docs')
    expect(() => uploadDirectory('/workspace', '../notes.txt')).toThrow('Invalid upload path')
  })

  it('drains all directory batches and captures drop handles before awaiting', async () => {
    const entry = (name: string) => ({ isFile: true, isDirectory: false,
      file: (resolve: (file: File) => void) => resolve(new File([name], name)) })
    const batches = [[entry('a.txt')], [entry('b.txt')], []]
    const directory = { name: 'docs', isFile: false, isDirectory: true,
      createReader: () => ({ readEntries: (resolve: (entries: unknown[]) => void) => resolve(batches.shift()!) }) }
    const capture = vi.fn(() => directory)
    const result = uploadItemsFromDrop({ items: [{ kind: 'file', webkitGetAsEntry: capture }], files: [] } as unknown as DataTransfer)
    expect(capture).toHaveBeenCalledOnce()
    expect((await result).map(item => item.relativePath)).toEqual(['docs/a.txt', 'docs/b.txt'])
  })

  it('drops onto one tree folder and inserts a file reference without opening its preview', async () => {
    const listDirectory = vi.fn(async () => ({ path: '/workspace', home: '/workspace', crumbs: [], truncated: false,
      entries: [
        { name: 'docs', path: '/workspace/docs', kind: 'directory' as const, hidden: false },
        { name: 'my notes.txt', path: '/workspace/my notes.txt', kind: 'file' as const, hidden: false },
      ] }))
    const uploadFile = vi.fn(async () => 'docs/project/notes.txt')
    const onReference = vi.fn(() => true)
    const onOpenFile = vi.fn()
    const readFile = vi.fn()
    const parentDrop = vi.fn()
    render(<div onDrop={parentDrop}><WorkspaceFilePanel sessionId={'folder-upload' as SessionId}
      cwd="/workspace" workspaces={{ listDirectory, readFile }} uploadFile={uploadFile}
      onOpenFile={onOpenFile} onReference={onReference} layout="workspace" t={t} /></div>)
    const folder = await screen.findByRole('button', { name: 'docs, 文件夹' })
    const file = new File(['notes'], 'notes.txt')
    Object.defineProperty(file, 'webkitRelativePath', { value: 'project/notes.txt' })
    fireEvent.drop(folder, { dataTransfer: { types: ['Files'], files: [file] } })
    await waitFor(() => expect(uploadFile).toHaveBeenCalledExactlyOnceWith('/workspace/docs/project', file, expect.any(AbortSignal), expect.any(Function)))
    expect(parentDrop).not.toHaveBeenCalled()
    fireEvent.click(screen.getByRole('button', { name: t('file.referenceEntry', { name: 'my notes.txt' }) }))
    expect(onReference).toHaveBeenCalledExactlyOnceWith('/workspace/my notes.txt', '', false)
    expect(onOpenFile).not.toHaveBeenCalled()
    expect(readFile).not.toHaveBeenCalled()
  })
})
