// @vitest-environment jsdom

import { afterEach, expect, it, vi } from 'vitest'
import { cleanup, fireEvent, render, screen } from '@testing-library/react'
import { makeTranslate } from '@deepseek-ai/dsh-client-test-runtime'
import { en as commonEn } from '@deepseek-ai/dsh-client-locale/src/locales/en.ts'
import { en } from '../src/client/locales.ts'
import { FileChangesMenu } from '../src/client/skeleton/FileChangesMenu.tsx'
import { rememberManualFileChange } from '../src/client/skeleton/file-changes.ts'
import type { WorkspaceManualFileChange } from '../src/client/contract/slots.ts'

afterEach(() => { cleanup(); vi.restoreAllMocks() })

it('retains successful edit comparisons within both count and UTF-8 storage bounds', () => {
  let changes: readonly WorkspaceManualFileChange[] = []
  expect(rememberManualFileChange(changes, 'same.txt', 'same', 'same')).toBe(changes)
  for (let index = 0; index < 25; index++) {
    changes = rememberManualFileChange(changes, `file-${index}.ts`, 'before', 'after')
  }
  expect(changes).toHaveLength(20)
  expect(changes[0]?.path).toBe('file-24.ts')
  for (let index = 0; index < 8; index++) {
    changes = rememberManualFileChange(changes, `large-${index}.ts`, 'x'.repeat(30_000), 'y'.repeat(30_000))
  }
  expect(new TextEncoder().encode(JSON.stringify(changes)).byteLength).toBeLessThanOrEqual(256 * 1024)
  const oversized = rememberManualFileChange(changes, 'large.txt', 'before', '\u6d4b'.repeat(30_000))
  expect(oversized[0]?.diff).toBeNull()
  expect(oversized[0]?.path).toBe('large.txt')
})

it('opens manual comparisons in the existing modal and keeps native tool targets', () => {
  const changes = rememberManualFileChange([], '/workspace/src/main.ts', 'const value = 1', 'const value = 2')
  const tool = { path: 'tool.txt', time: 1, target: { turnSeq: 1, callId: 'write' } }
  const onOpenChange = vi.fn()
  render(<FileChangesMenu listChanges={() => [tool]} manualChanges={changes} onOpenChange={onOpenChange} t={makeTranslate(en, commonEn)} />)
  fireEvent.click(screen.getByRole('button', { name: 'File changes' }))
  fireEvent.click(screen.getByRole('button', { name: 'main.ts' }))
  expect(screen.getByRole('dialog', { name: 'File changes' }).querySelector('[data-diff]')).toBeTruthy()
  expect(screen.getByText('const value = 1')).toBeTruthy()
  expect(screen.getByText('const value = 2')).toBeTruthy()
  expect(onOpenChange).not.toHaveBeenCalled()
  fireEvent.click(screen.getByRole('button', { name: 'Cancel' }))
  fireEvent.click(screen.getByRole('button', { name: 'File changes' }))
  fireEvent.click(screen.getByRole('button', { name: 'tool.txt' }))
  fireEvent.click(screen.getByRole('button', { name: 'View operation' }))
  expect(onOpenChange).toHaveBeenCalledExactlyOnceWith(tool)
})
