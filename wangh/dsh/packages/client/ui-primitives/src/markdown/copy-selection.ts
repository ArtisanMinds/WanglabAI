/** Semantic selection copying shared by Markdown documents and assistant replies. */
import { clipboardHtml } from '../clipboard-html.ts'
import { domToMarkdown } from './copy-markdown.ts'

function elementOf(node: Node): Element | null {
  return node.nodeType === 1 ? node as Element : node.parentElement
}

/**
 * Copy a selection contained by one rendered Markdown owner, retaining complete formulae.
 * @param event - Native copy event; editable fields and claimed events keep their own behavior.
 * @param root - Mounted, sanitized Markdown container that owns both selection endpoints.
 */
export function copyMarkdownSelection(event: ClipboardEvent, root: Element): void {
  if (event.defaultPrevented || event.clipboardData === null) return
  const target = event.target instanceof Element ? event.target : null
  if (target?.closest('input, textarea, [contenteditable="true"]')) return
  const document = root.ownerDocument
  const selection = document.getSelection()
  if (selection === null || selection.isCollapsed || selection.rangeCount !== 1) return
  const range = selection.getRangeAt(0).cloneRange()
  if (!root.contains(range.startContainer) || !root.contains(range.endContainer)) return
  const start = elementOf(range.startContainer)
  const end = elementOf(range.endContainer)
  if (start?.closest('input, textarea, [contenteditable="true"]')
    || end?.closest('input, textarea, [contenteditable="true"]')) return
  const startCode = start?.closest('pre, code')
  const endCode = end?.closest('pre, code')
  let markdown: string
  let html: string | undefined
  try {
    if (startCode != null && startCode === endCode) {
      markdown = range.toString()
    } else {
      const startMath = start?.closest('[data-math-source]')
        ?? start?.closest('.katex-display')
        ?? start?.closest('.katex')
      const endMath = end?.closest('[data-math-source]')
        ?? end?.closest('.katex-display')
        ?? end?.closest('.katex')
      if (startMath != null && root.contains(startMath)) range.setStartBefore(startMath)
      if (endMath != null && root.contains(endMath)) range.setEndAfter(endMath)
      const container = document.createElement('div')
      const common = elementOf(range.commonAncestorContainer)
      const clone = range.cloneContents()
      if (common?.matches('a, strong, b, em, i, del, s, blockquote, h1, h2, h3, h4, h5, h6')) {
        const wrapper = common.cloneNode(false)
        wrapper.appendChild(clone)
        container.appendChild(wrapper)
      } else container.appendChild(clone)
      markdown = domToMarkdown(container)
      html = clipboardHtml(container)
    }
    if (markdown === '') return
    event.clipboardData.setData('text/plain', markdown)
    event.clipboardData.setData('text/markdown', markdown)
    if (html !== undefined) event.clipboardData.setData('text/html', html)
    event.preventDefault()
  } catch (error) {
    // Detached ranges or clipboard failures retain the browser's default copy.
    void error
  }
}
