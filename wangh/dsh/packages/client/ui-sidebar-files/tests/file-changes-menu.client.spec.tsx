// @vitest-environment jsdom
import { cleanup, fireEvent, render } from '@testing-library/react'
import { afterEach, expect, it, vi } from 'vitest'
import { makeTranslate } from '@deepseek-ai/dsh-client-test-runtime'
import { FileChangesMenu } from '../src/client/FileChangesMenu.tsx'
import { en, zh } from '../src/client/locales.ts'

afterEach(cleanup)

it.each([zh, en])('shows available changes and distinguishes missing history from preview limits', dictionary => {
  const openFile = vi.fn()
  const view = render(<FileChangesMenu listChanges={() => [
    { id: 'recent', time: 4, path: 'draw_cat.py', source: 'manual', diffs: [
      { path: 'draw_cat.py', oldText: 'colour = "red"', newText: 'colour = "tan"' },
    ] },
    { id: 'old', time: 1, path: 'draw_cat.py', source: 'tool' },
    { id: 'large', time: 2, path: 'draw_cat.py', source: 'manual', previewOmission: 'size-limit' },
    { id: 'complex', time: 3, path: 'draw_cat.py', source: 'manual', previewOmission: 'comparison-limit' },
  ]} compareFiles={vi.fn()} files={[]} openFile={openFile} t={makeTranslate(dictionary)} />)
  fireEvent.click(view.getByRole('button', { name: dictionary['file.changes'] }))
  expect(view.getByText('colour = "red"')).toBeTruthy()
  expect(view.getByText('colour = "tan"')).toBeTruthy()
  expect(view.getByText(dictionary['file.diffUnavailable'])).toBeTruthy()
  expect(view.getByText(dictionary['file.diffTooLarge'])).toBeTruthy()
  expect(view.getByText(dictionary['file.diffComparisonLimit'])).toBeTruthy()
  expect(view.getByText(dictionary['file.modelEdit'])).toBeTruthy()
  fireEvent.click(view.getAllByRole('button', { name: dictionary['file.openChanged'] })[1]!)
  expect(openFile).toHaveBeenCalledWith('draw_cat.py')
})
