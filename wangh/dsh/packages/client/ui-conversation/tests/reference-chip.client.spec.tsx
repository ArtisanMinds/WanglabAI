// @vitest-environment jsdom
/**
 * ReferenceChip visual face: icon selection per appearance, the trigger
 * marker fallback, label truncation container, and invalid styling.
 */
import { afterEach, describe, expect, it } from 'vitest'
import { cleanup, render } from '@testing-library/react'
import { ReferenceChip } from '../src/client/input/editor/ReferenceChip.tsx'
import { FileTypeIcon } from '@deepseek-ai/dsh-client-ui-primitives/client'

afterEach(cleanup)

describe('ReferenceChip', () => {
  it.each(['notes.txt', 'budget.xlsx', 'report.pdf', 'letter.docx', 'index.tsx', '.env', 'CMakeLists.txt'])(
    'retains %s category artwork in a 14px file chip', (label) => {
      const chip = render(<ReferenceChip label={label} appearance="file" invalid={false} />).container.querySelector('svg')!
      const canonical = render(<FileTypeIcon path={label} size={14} />).container.querySelector('svg')!
      expect(chip.innerHTML).toBe(canonical.innerHTML)
      expect(chip.getAttribute('viewBox')).toBe(canonical.getAttribute('viewBox'))
      expect(chip.getAttribute('width')).toBe('14')
      for (const className of canonical.classList) expect(chip.classList.contains(className)).toBe(true)
    },
  )

  it('renders the domain icon and the label', () => {
    const { container, getByTitle } = render(
      <ReferenceChip label="Research notes" appearance="session" invalid={false} />,
    )
    expect(getByTitle('Research notes')).toBeTruthy()
    expect(container.querySelector('svg')).not.toBeNull()
    expect(container.textContent).toBe('Research notes')
  })

  it('falls back to the trigger marker without an appearance', () => {
    const { container } = render(<ReferenceChip label="commit-helper" invalid={false} />)
    expect(container.querySelector('svg')).toBeNull()
    expect(container.textContent).toBe('@commit-helper')
  })

  it('applies the invalid styling bit', () => {
    const { container } = render(<ReferenceChip label="gone" appearance="folder" invalid />)
    const chip = container.firstElementChild
    expect(chip).not.toBeNull()
    expect([...(chip?.classList ?? [])].some(name => name.includes('invalid'))).toBe(true)
  })
})
