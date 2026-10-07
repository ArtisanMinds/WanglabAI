import { clipboardHtml } from '@deepseek-ai/dsh-client-ui-primitives'
import { domToMarkdown } from './message-copy-markdown.ts'

/**
 * Read only the selected reply's mounted text blocks when its copy button is pressed.
 * @param anchor - Copy control inside the current transcript.
 * @param sequence - Closing assistant event, scoped to that transcript.
 * @returns Rich HTML, or undefined when the message is not mounted.
 */
export function assistantClipboardHtml(anchor: HTMLElement, sequence: number): string | undefined {
  const messages = anchor.closest('[data-chat-flow]')?.querySelectorAll(`[data-assistant-seq="${sequence}"]`)
  if (messages === undefined || messages.length === 0) return undefined
  const container = anchor.ownerDocument.createElement('div')
  const text = Array.from(messages).flatMap(message => Array.from(message.querySelectorAll('[data-assistant-text]'))).filter(block => block.textContent?.trim() || block.querySelector('img') !== null)
  const blocks = text.length > 0 ? text : Array.from(messages).flatMap(message => Array.from(message.querySelectorAll('[data-reasoning-markdown]')))
  for (const block of blocks) {
    container.appendChild(block.cloneNode(true))
  }
  for (const image of Array.from(messages).flatMap(message => Array.from(message.querySelectorAll('img')))) {
    if (!blocks.some(block => block.contains(image))) container.appendChild(image.cloneNode(true))
  }
  for (const image of container.querySelectorAll('img')) {
    image.closest('button, [role="button"]')?.setAttribute('data-copy-content', '')
  }
  return container.childNodes.length === 0 ? undefined : clipboardHtml(container)
}

/** Convert the mounted image to PNG without another authenticated download. */
export function assistantClipboardImage(anchor: HTMLElement, sequence: number): Promise<Blob> | undefined {
  const image = anchor.closest('[data-chat-flow]')?.querySelector(`[data-assistant-seq="${sequence}"] img`)
  if (!(image instanceof HTMLImageElement) || !image.complete || image.naturalWidth === 0
    || typeof ClipboardItem === 'undefined' || !navigator.clipboard?.write) return undefined
  try {
    const canvas = image.ownerDocument.createElement('canvas')
    canvas.width = image.naturalWidth
    canvas.height = image.naturalHeight
    const context = canvas.getContext('2d')
    if (context === null) return undefined
    context.drawImage(image, 0, 0)
    return new Promise((resolve, reject) => canvas.toBlob(blob => {
      canvas.width = canvas.height = 0
      if (blob === null) reject(new Error('Image encoding failed'))
      else resolve(blob)
    }, 'image/png'))
  } catch {
    return undefined
  }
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
