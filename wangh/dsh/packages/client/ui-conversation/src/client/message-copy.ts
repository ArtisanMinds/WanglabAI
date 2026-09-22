import { clipboardHtml } from '@deepseek-ai/dsh-client-ui-primitives'
import { domToMarkdown } from './message-copy-markdown.ts'

/**
 * Read only the selected reply's mounted text blocks when its copy button is pressed.
 * @param anchor - Copy control inside the current transcript.
 * @param sequence - Closing assistant event, scoped to that transcript.
 * @returns Rich HTML, or undefined when the message is not mounted.
 */
export function assistantClipboardHtml(anchor: HTMLElement, sequence: number): string | undefined {
  const message = anchor.closest('[data-chat-flow]')?.querySelector(`[data-assistant-seq="${sequence}"]`)
  if (message == null) return undefined
  const container = anchor.ownerDocument.createElement('div')
  const text = Array.from(message.querySelectorAll('[data-assistant-text]')).filter(block => block.textContent?.trim())
  const blocks = text.length > 0 ? text : message.querySelectorAll('[data-reasoning-markdown]')
  for (const block of blocks) {
    container.appendChild(block.cloneNode(true))
  }
  return container.childNodes.length === 0 ? undefined : clipboardHtml(container)
}

function elementOf(node: Node): Element | null {
  return node.nodeType === 1 ? node as Element : node.parentElement
}

/** Preserve rendered Markdown when copying within one assistant reply. */
export function copyAssistantSelection(event: ClipboardEvent): void {
  if (event.defaultPrevented || event.clipboardData === null) return
  const target = event.target instanceof Element ? event.target : null
  if (target?.closest('input, textarea, [contenteditable="true"]')) return
  const selection = document.getSelection()
  if (selection === null || selection.isCollapsed || selection.rangeCount !== 1) return
  const range = selection.getRangeAt(0).cloneRange()
  const start = elementOf(range.startContainer)
  const end = elementOf(range.endContainer)
  const message = start?.closest('[data-chat-flow-kind="assistant-step"]')
  if (message == null || message !== end?.closest('[data-chat-flow-kind="assistant-step"]')) return
  if (start?.closest('input, textarea, [contenteditable="true"]')
    || end?.closest('input, textarea, [contenteditable="true"]')) return
  const startCode = start?.closest('pre, code')
  const endCode = end?.closest('pre, code')
  let markdown: string
  let html: string | undefined
  try {
    if (startCode != null && startCode === endCode) {
      // Our Shiki and streaming trees both contain real newline text nodes.
      markdown = range.toString()
    } else {
      const startMath = start?.closest('[data-math-source]') ?? start?.closest('.katex-display, .katex')
      const endMath = end?.closest('[data-math-source]') ?? end?.closest('.katex-display, .katex')
      if (startMath != null) range.setStartBefore(startMath)
      if (endMath != null) range.setEndAfter(endMath)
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
  } catch {
    // Clipboard or detached-range failures retain the browser's default copy.
  }
}
