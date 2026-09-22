// @vitest-environment jsdom
import { afterEach, expect, it, vi } from 'vitest'
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { makeTranslate } from '@deepseek-ai/dsh-client-test-runtime'
import { en as commonEn } from '@deepseek-ai/dsh-client-locale/src/locales/en.ts'
import { en } from '../src/client/locales.ts'
import { FileChangesMenu } from '../src/client/skeleton/FileChangesMenu.tsx'
import type { CompareWorkspaceFiles, FileComparison } from '../src/client/contract/file-comparison.ts'
import { parseFileComparison } from '../src/client/contract/file-comparison.ts'

afterEach(cleanup)
const result: FileComparison = {
  original: { name: 'a.txt', notices: [] }, revised: { name: 'b.txt', notices: [] }, additions: 1, deletions: 1,
  hunks: [{ header: '@@ -1,1 +1,1 @@', lines: [
    { type: 'removed', oldNumber: 1, newNumber: null, content: 'before' },
    { type: 'added', oldNumber: null, newNumber: 1, content: 'after' },
  ] }],
}

it('rejects incompatible executor output before the view renders it', () => {
  expect(parseFileComparison(result)).toBe(result)
  expect(parseFileComparison({ hunks: [] })).toBeNull()
  expect(parseFileComparison({ ...result, original: { name: 'a.txt', notices: null } })).toBeNull()
  expect(parseFileComparison({ ...result, hunks: [{ header: 'diff', lines: [null] }] })).toBeNull()
})

it('compares chosen files and closes the request when the existing dialog closes', async () => {
  const compareFiles = vi.fn<CompareWorkspaceFiles>().mockResolvedValueOnce(result)
  let activeSignal: AbortSignal | undefined
  render(<FileChangesMenu listChanges={() => []} onOpenChange={vi.fn()}
    compareFiles={compareFiles} files={['a.txt', 'b.txt']} currentPath="a.txt" t={makeTranslate(en, commonEn)} />)
  fireEvent.click(screen.getByRole('button', { name: 'File changes' }))
  fireEvent.click(screen.getByRole('tab', { name: 'Compare files' }))
  fireEvent.change(screen.getByLabelText('Revised file'), { target: { value: 'b.txt' } })
  fireEvent.click(screen.getByRole('button', { name: 'Compare files' }))
  await screen.findByText('+1 −1')
  expect(screen.getByText(/before/)).toBeTruthy()
  expect(screen.getByText(/after/)).toBeTruthy()
  expect(compareFiles.mock.calls[0]?.slice(0, 3)).toEqual(['a.txt', 'b.txt', false])
  compareFiles.mockReset().mockImplementation((_a, _b, _ignore, signal) => {
    activeSignal = signal
    return new Promise(() => {})
  })
  fireEvent.click(screen.getByRole('button', { name: 'Compare files' }))
  await waitFor(() => { expect(activeSignal).toBeDefined() })
  fireEvent.keyDown(document, { key: 'Escape' })
  expect(activeSignal?.aborted).toBe(true)
  expect(screen.queryByRole('dialog')).toBeNull()
})
