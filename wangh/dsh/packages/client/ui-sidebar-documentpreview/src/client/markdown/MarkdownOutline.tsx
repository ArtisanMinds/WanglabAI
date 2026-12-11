/** On-demand navigation over headings already rendered in the current document. */
import { useRef, useState } from 'react'
import type { ReactNode } from 'react'
import { Button, IconListPenOutlineRegular, Menu, MenuItemButton, Tooltip } from '@deepseek-ai/dsh-client-ui-primitives/client'
import type { PropsLocale } from '@deepseek-ai/dsh-client-ui-slots/client'
import type {} from './locales.ts'
import css from './MarkdownOutline.module.css'

interface Heading {
  element: HTMLElement
  level: number
  text: string
}

/**
 * Keep a zero-height control inside the document, with no parsing or observation while closed.
 * A changed source closes an old outline; reopening collects the current rendered headings.
 * @param props - current source and locale-owned control labels.
 * @returns a sticky outline button and the shared keyboard-accessible menu.
 */
export function MarkdownOutline({ source, t }: PropsLocale<'documentMarkdown'> & { source: string }): ReactNode {
  const bar = useRef<HTMLDivElement>(null)
  const [snapshot, setSnapshot] = useState<{ source: string; headings: Heading[] }>()
  const open = snapshot !== undefined && snapshot.source === source
  const close = (): void => { setSnapshot(undefined) }
  const toggle = (): void => {
    if (open) { close(); return }
    const headings: Heading[] = []
    const container = bar.current?.parentElement
    if (container === null || container === undefined) return
    for (const element of container.querySelectorAll<HTMLElement>('h1, h2, h3, h4, h5, h6')) {
      if (element.closest('[data-footnotes]') !== null) continue
      const text = element.textContent.trim()
      if (text !== '') headings.push({ element, level: Number(element.tagName.slice(1)), text })
    }
    setSnapshot({ source, headings })
  }
  return (
    <div ref={bar} className={css.bar}>
      <Menu open={open} onClose={close} align="end" portal dense autoFocus className={css.menu}
        listClassName={css.list}
        items={open && snapshot.headings.length === 0 ? [{ type: 'label', id: 'empty', text: t('outline.empty') }] : []}
        anchor={(
          <Tooltip label={t('outline.label')} side="left" delayMs={500}>
            <Button variant="toolbar" size="sm" className={css.button} aria-label={t('outline.label')}
              aria-expanded={open} aria-haspopup="menu" data-document-outline onClick={toggle}>
              <IconListPenOutlineRegular size={16} />
            </Button>
          </Tooltip>
        )}>
        {open && snapshot.headings.map((heading, index) => (
          <MenuItemButton key={index} onSelect={() => {
            heading.element.scrollIntoView({ block: 'start', behavior: 'auto' })
            close()
          }}>
            <span className={css.item} data-level={heading.level} data-document-outline-item title={heading.text}>
              <span className={css.level} aria-hidden="true">{heading.level}</span>
              <span className={css.text}>{heading.text}</span>
            </span>
          </MenuItemButton>
        ))}
      </Menu>
    </div>
  )
}
