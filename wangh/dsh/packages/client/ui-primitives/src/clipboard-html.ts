/** Semantic clipboard HTML shared by message, selection, and table copying. */

/**
 * Convert safely rendered Markdown to portable HTML without theme or control chrome.
 * @param root - Container of already sanitized renderer elements, never raw model HTML.
 * @returns UTF-8 HTML with native MathML and the formula's original TeX annotation.
 */
export function clipboardHtml(root: Element): string {
  const clone = root.cloneNode(true) as Element
  for (const formula of clone.querySelectorAll('.katex')) {
    const math = formula.querySelector('math')
    if (math === null) continue
    const wrapper = formula.closest('[data-math-source]') ?? formula.closest('.katex-display') ?? formula
    // KaTeX draws U+2225 upright as a norm fence; Office fonts draw the
    // same character as a slanted parallel relation. Preserve real relations.
    for (const delimiter of math.querySelectorAll('mi[mathvariant="normal"], mo[stretchy], mo[fence]')) {
      if (delimiter.textContent === '\u2225') delimiter.textContent = '\u2016'
    }
    wrapper.replaceWith(math)
  }
  for (const block of clone.querySelectorAll('.md-code-block')) {
    const pre = block.querySelector('pre')
    if (pre !== null) block.replaceWith(pre)
  }
  for (const element of clone.querySelectorAll('*')) {
    if (element.matches('[data-copy-ignore], [role="tooltip"], [data-decoration], [aria-hidden="true"], script, style, iframe, object, input, textarea, svg')
      || element.matches('button, [role="button"]') && !element.matches('[data-copy-href], [data-copy-content]')) {
      element.remove()
      continue
    }
    if (element.hasAttribute('data-copy-href')) {
      const link = clone.ownerDocument.createElement('a')
      link.setAttribute('href', element.getAttribute('data-copy-href')!)
      link.append(...element.childNodes)
      element.replaceWith(link)
    } else if (element.matches('button, [role="button"]')) {
      element.replaceWith(...element.childNodes)
    }
    for (const attribute of Array.from(element.attributes)) {
      if (attribute.name === 'class' || attribute.name === 'style' || attribute.name === 'id'
        || attribute.name === 'tabindex' || attribute.name.startsWith('aria-')
        || attribute.name.startsWith('data-') || attribute.name.startsWith('on')) {
        element.removeAttribute(attribute.name)
      }
    }
  }
  for (const math of clone.querySelectorAll('math')) {
    math.setAttribute('xmlns', 'http://www.w3.org/1998/Math/MathML')
    // Isolate equation fonts from the destination document's prose style.
    math.setAttribute('style', 'font-family: Cambria Math, serif')
  }
  return `<html><head><meta charset="utf-8"></head><body>${clone.innerHTML}</body></html>`
}
