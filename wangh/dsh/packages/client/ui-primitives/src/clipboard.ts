// Host clipboard write shared by Web UI copy controls. Success feedback stays
// with each control; this helper only reports whether the host accepted a write.

/**
 * Write text and optional semantic HTML to the host clipboard, preferring the async Clipboard API and
 * falling back to `execCommand('copy')` on hosts (jsdom, insecure contexts)
 * that omit it.
 * @param text - the exact text to place on the clipboard.
 * @param html - optional rich content; hosts without rich clipboard support retain the plain text.
 * @param image - optional PNG or pending PNG encoding from a mounted preview.
 * @returns true only when the host accepted the write.
 */
export async function writeClipboard(text: string, html?: string, image?: Blob | Promise<Blob>): Promise<boolean> {
  /* oxlint-disable-next-line typescript/no-unnecessary-condition */
  if (html !== undefined && typeof ClipboardItem !== 'undefined' && navigator.clipboard?.write) {
    try {
      await navigator.clipboard.write([new ClipboardItem({
        'text/plain': new Blob([text], { type: 'text/plain' }),
        'text/html': new Blob([html], { type: 'text/html' }),
        ...(image === undefined ? {} : { 'image/png': image }),
      })])
      return true
    } catch {
      // Some embedded hosts permit plain text but reject rich clipboard data.
      if (image !== undefined) return writeClipboard(text, html, undefined)
    }
  }
  // lib.dom types clipboard non-optional, but insecure contexts omit it —
  // that runtime gap is exactly what this guard detects.
  /* oxlint-disable-next-line typescript/no-unnecessary-condition */
  if (navigator.clipboard?.writeText) {
    try {
      await navigator.clipboard.writeText(text)
      return true
    } catch {
      // Denied permissions / iframe policy — do not claim success.
      return false
    }
  }
  // jsdom and older hosts: best-effort execCommand path when present.
  // execCommand('copy') is the only clipboard fallback where the async API
  // is missing; deprecated but deliberately retained.
  /* oxlint-disable typescript/no-deprecated */
  const exec = typeof document.execCommand === 'function'
    ? document.execCommand.bind(document)
    : undefined
  if (exec === undefined) return false
  const el = document.createElement('textarea')
  el.value = text
  el.setAttribute('readonly', '')
  el.style.position = 'fixed'
  el.style.left = '-9999px'
  const active = document.activeElement instanceof HTMLElement ? document.activeElement : null
  const selection = document.getSelection()
  const ranges = selection === null ? [] : Array.from({ length: selection.rangeCount }, (_, i) => selection.getRangeAt(i).cloneRange())
  const onCopy = (event: ClipboardEvent) => {
    if (html === undefined || event.clipboardData === null) return
    event.clipboardData.setData('text/plain', text)
    event.clipboardData.setData('text/html', html)
    event.preventDefault()
  }
  document.body.appendChild(el)
  el.select()
  el.addEventListener('copy', onCopy)
  try {
    return exec('copy')
  } catch {
    return false
  } finally {
    el.removeEventListener('copy', onCopy)
    el.remove()
    active?.focus({ preventScroll: true })
    selection?.removeAllRanges()
    for (const range of ranges) selection?.addRange(range)
  }
  /* oxlint-enable typescript/no-deprecated */
}
