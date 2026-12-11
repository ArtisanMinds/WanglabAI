// @vitest-environment jsdom
import { cleanup, render } from '@testing-library/react'
import { afterEach, expect, it, vi } from 'vitest'
import katex from 'katex'
import { renderTexToReact } from '../src/client/markdown/katex.tsx'
import { clipboardHtml } from '../src/client/clipboard-html.ts'

afterEach(() => { cleanup(); vi.restoreAllMocks() })

it('reuses identical formula output across mounts while retaining each authored source and MathML copy', () => {
  const generate = vi.spyOn(katex, 'renderToString')
  const expression = String.raw`E_{cache}=mc^2`
  const source = `$${expression}$`
  const first = render(<>{renderTexToReact(expression, false, source)}</>)
  const second = render(<>{renderTexToReact(expression, false, `\\(${expression}\\)`)}</>)

  expect(generate).toHaveBeenCalledTimes(1)
  expect(first.container.querySelector('[data-math-source]')?.getAttribute('data-math-source')).toBe(source)
  expect(second.container.querySelector('[data-math-source]')?.getAttribute('data-math-source')).toBe(`\\(${expression}\\)`)
  expect(first.container.querySelector('math')).not.toBeNull()
  expect(second.container.querySelector('math')).not.toBeNull()
  const copied = new DOMParser().parseFromString(clipboardHtml(second.container), 'text/html')
  expect(copied.querySelector('math annotation')?.textContent).toBe(expression)
  expect(copied.querySelector('.katex-html')).toBeNull()
})

it('separates inline and display caches and preserves explicit equation tags', () => {
  const generate = vi.spyOn(katex, 'renderToString')
  const expression = String.raw`a_{cache}=b`
  const inline = render(<>{renderTexToReact(expression, false)}</>)
  const display = render(<>{renderTexToReact(expression, true)}</>)
  expect(generate).toHaveBeenCalledTimes(2)
  expect(inline.container.querySelector('.katex-display')).toBeNull()
  expect(display.container.querySelector('.katex-display')).not.toBeNull()
  const tagged = String.raw`c_{cache}=d\tag{R}\label{eq:cache}`
  const first = render(<>{renderTexToReact(tagged, true)}</>)
  const second = render(<>{renderTexToReact(tagged, true)}</>)
  expect(generate).toHaveBeenCalledTimes(3)
  expect(first.container.querySelector('.katex-tag')?.textContent).toContain('(R)')
  expect(second.container.querySelector('.katex-tag')?.textContent).toContain('(R)')
  expect(second.container.querySelector('annotation')?.textContent).toBe(tagged)
})

it('keeps mutable macro definitions local to each miss and unsupported formulas readable', () => {
  const generate = vi.spyOn(katex, 'renderToString')
  const defining = String.raw`\gdef\cachedformula{x}\cachedformula`
  render(<>{renderTexToReact(defining, false)}</>)
  const unsupported = String.raw`\cachedformula`
  const firstError = render(<>{renderTexToReact(unsupported, false, `$${unsupported}$`)}</>)
  const secondError = render(<>{renderTexToReact(unsupported, false, `$${unsupported}$`)}</>)
  render(<>{renderTexToReact(defining, false)}</>)

  expect(generate).toHaveBeenCalledTimes(3)
  expect(generate.mock.calls[0]?.[1]?.macros).not.toBe(generate.mock.calls[1]?.[1]?.macros)
  expect(firstError.container.textContent).toBe(`$${unsupported}$`)
  expect(secondError.container.querySelector('.katex')).toBeNull()
})

it('evicts old generated output rather than accumulating every visited formula', () => {
  const generate = vi.spyOn(katex, 'renderToString')
  const expressions = Array.from({ length: 65 }, (_, index) => `x_{cacheEviction${index}}`)
  for (const expression of expressions) {
    const view = render(<>{renderTexToReact(expression, false)}</>)
    view.unmount()
  }
  expect(generate).toHaveBeenCalledTimes(65)
  render(<>{renderTexToReact(expressions[0]!, false)}</>)
  expect(generate).toHaveBeenCalledTimes(66)
})

it('does not retain a generated output larger than the shared character budget', () => {
  const generate = vi.spyOn(katex, 'renderToString').mockReturnValue(' '.repeat(2_000_001))
  const expression = 'x_{cacheOversize}'
  const first = render(<>{renderTexToReact(expression, false)}</>)
  first.unmount()
  render(<>{renderTexToReact(expression, false)}</>)
  expect(generate).toHaveBeenCalledTimes(2)
})
