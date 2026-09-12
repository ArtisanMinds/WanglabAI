// Heading discovery and selection references adapted from DSH-better-sidebar.
// Copyright (c) 2026 dsh-external. MIT; see SIDEBAR_LICENSE.md.
import { useCallback, useEffect, useRef, useState, type CSSProperties, type RefObject } from 'react'
import { IconLinkOutline16, IconListPenOutline16, Menu, Tooltip } from '@deepseek-ai/dsh-client-ui-primitives'
import type { TranslateNS } from '@deepseek-ai/dsh-client-ui-slots'
import css from './WorkspaceFilePanel.module.css'

interface Heading {
  element: HTMLElement
  text: string
  level: number
}

/** Document actions read the rendered preview only when selected or opened. */
export function FilePreviewActions({ container, path, content, markdown, onReference, t }: {
  container: RefObject<HTMLDivElement | null>
  path: string
  content: string
  markdown: boolean
  onReference?: (path: string, text: string) => boolean
  t: TranslateNS<'conversation'>
}) {
  const [headings, setHeadings] = useState<Heading[]>([])
  const [open, setOpen] = useState(false)
  const [selection, setSelection] = useState('')
  const referenceRef = useRef<HTMLButtonElement>(null)
  const selectedText = useCallback((): string => {
    const preview = container.current
    const current = window.getSelection()
    return preview !== null && current !== null
      && preview.contains(current.anchorNode) && preview.contains(current.focusNode)
      ? current.toString().trim() : ''
  }, [container])

  useEffect(() => { setOpen(false); setSelection('') }, [content, path])

  useEffect(() => {
    const preview = container.current
    if (preview === null || onReference === undefined) return
    const readSelection = (): void => { setSelection(selectedText()) }
    const dismiss = (): void => { setSelection('') }
    const key = (event: KeyboardEvent): void => { if (event.key === 'Escape') dismiss() }
    const outside = (event: PointerEvent): void => {
      if (event.target instanceof Node && !preview.contains(event.target)
        && !referenceRef.current?.contains(event.target)) dismiss()
    }
    preview.addEventListener('pointerup', readSelection)
    preview.addEventListener('keyup', readSelection)
    preview.addEventListener('scroll', dismiss)
    document.addEventListener('keydown', key)
    document.addEventListener('pointerdown', outside)
    document.addEventListener('visibilitychange', dismiss)
    window.addEventListener('blur', dismiss)
    return () => {
      preview.removeEventListener('pointerup', readSelection)
      preview.removeEventListener('keyup', readSelection)
      preview.removeEventListener('scroll', dismiss)
      document.removeEventListener('keydown', key)
      document.removeEventListener('pointerdown', outside)
      document.removeEventListener('visibilitychange', dismiss)
      window.removeEventListener('blur', dismiss)
    }
  }, [container, onReference, selectedText])

  const openOutline = (): void => {
    if (open) { setOpen(false); return }
    const entries: Heading[] = []
    for (const element of container.current?.querySelectorAll<HTMLElement>('h1, h2, h3, h4, h5, h6') ?? []) {
      const text = element.textContent?.trim() ?? ''
      if (text !== '') entries.push({ element, text, level: Number(element.tagName[1]) })
    }
    setHeadings(entries)
    setOpen(true)
  }

  return <>
    {markdown && <Menu
      open={open}
      portal
      compact
      align="end"
      anchor={<Tooltip label={t('file.outline')} side="bottom">
        <button type="button" className={css.iconButton} aria-label={t('file.outline')}
          aria-expanded={open} onClick={openOutline}><IconListPenOutline16 /></button>
      </Tooltip>}
      items={headings.length === 0
        ? [{ type: 'label', id: 'empty', text: t('file.noHeadings') }]
        : headings.map((heading, index) => ({
          id: String(index),
          label: <span className={css.outlineHeading} style={{ '--outline-level': heading.level } as CSSProperties}>{heading.text}</span>,
        }))}
      onClose={() => { setOpen(false) }}
      onSelect={(id) => {
        const heading = headings[Number(id)]
        if (heading === undefined) return
        let parent = heading.element.parentElement
        while (parent !== null && parent !== container.current) {
          if (parent instanceof HTMLDetailsElement) parent.open = true
          parent = parent.parentElement
        }
        heading.element.scrollIntoView({ block: 'start', behavior: 'auto' })
        setOpen(false)
      }}
    />}
    {onReference !== undefined && <Tooltip label={t('file.quoteSelection')} side="bottom">
      <button ref={referenceRef} type="button" className={css.iconButton} aria-label={t('file.quoteSelection')}
        disabled={selection === ''}
        onPointerDown={(event) => { event.preventDefault() }}
        onClick={() => {
          const text = selectedText()
          if (text !== '' && onReference(path, text)) window.getSelection()?.removeAllRanges()
          setSelection('')
        }}><IconLinkOutline16 /></button>
    </Tooltip>}
  </>
}
