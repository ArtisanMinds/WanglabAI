/** FileTypeIcon's default per-category palette as CSS text. */
import { readFileSync } from 'node:fs'
import { fileURLToPath } from 'node:url'
import { describe, expect, it } from 'vitest'
import type { CodeFileType, FileType } from '@deepseek-ai/dsh-client-ui-primitives/client'

const css = readFileSync(fileURLToPath(new URL('../src/client/FileTypeIcon.module.css', import.meta.url)), 'utf8')

type TraditionalFileType = Exclude<FileType, CodeFileType>

const TYPE_COLORS: Readonly<Record<TraditionalFileType, string>> = {
  code: 'var(--dsw-static-deepseek-500, rgb(65, 118, 230))',
  excel: 'var(--dsw-static-green-500, rgb(34, 197, 94))',
  folder: 'var(--dsw-static-amber-400, rgb(247, 173, 49))',
  html: 'var(--dsw-static-deepseek-500, rgb(65, 118, 230))',
  image: 'var(--dsh-file-type-violet)',
  markdown: 'var(--dsw-static-deepseek-500, rgb(65, 118, 230))',
  other: 'var(--dsw-static-neutral-bluish-300, rgb(207, 211, 214))',
  pdf: 'var(--dsw-static-red-600, rgb(236, 19, 19))',
  ppt: 'var(--dsw-static-amber-500, rgb(245, 158, 11))',
  video: 'var(--dsh-file-type-violet)',
  word: 'var(--dsw-static-deepseek-450, rgb(86, 134, 254))',
}

describe('FileTypeIcon.module.css', () => {
  it.each(Object.entries(TYPE_COLORS) as [TraditionalFileType, string][])(
    '%s has its own default color',
    (type, color) => {
      const rule = css.match(new RegExp(`\\.${type}\\s*\\{([^}]*)\\}`))?.[1]
      expect(rule).toContain(`--dsh-file-type-default-color: ${color}`)
    },
  )

  it('keeps one caller override and the supplied violet in named variables', () => {
    expect(css).toContain('color: var(--dsh-file-type-icon-color, var(--dsh-file-type-default-color))')
    expect(css).toContain('--dsh-file-type-violet: rgb(139, 118, 246)')
  })
})
