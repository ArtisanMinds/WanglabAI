/** Semantic clipboard HTML shared by message, selection, and table copying. */

function displayParagraph(math: Element, content: Element): void {
  const parent = math.parentElement
  if (parent?.localName === 'p' && Array.from(parent.childNodes).every(
    node => node === math || node.nodeType === 3 && node.textContent?.trim() === '',
  )) parent.replaceWith(content)
  else math.replaceWith(content)
}

/** Translate only KaTeX's tagged-equation layout, never mathematical matrices. */
function taggedEquation(math: Element): HTMLTableElement | null {
  const semantics = Array.from(math.children).find(node => node.localName === 'semantics')
  const layout = semantics?.firstElementChild
  const row = layout?.firstElementChild
  const cells = Array.from(row?.children ?? [])
  if (layout?.localName !== 'mtable' || layout.getAttribute('width') !== '100%'
    || layout.children.length !== 1 || row?.localName !== 'mtr' || cells.length !== 4
    || cells.some(cell => cell.localName !== 'mtd')
    || cells[0]!.getAttribute('width') !== '50%' || cells[2]!.getAttribute('width') !== '50%'
    || cells[0]!.textContent?.trim() || cells[2]!.textContent?.trim()) return null

  const label = cells[3]!.textContent ?? ''
  // Office treats the spacing columns as mathematical matrix cells and does
  // not honor their percentage widths. Keep the equation in MathML, but put
  // its label in a document-width, borderless HTML table understood by Word.
  layout.replaceWith(...cells[1]!.childNodes)
  const table = math.ownerDocument.createElement('table')
  table.setAttribute('role', 'presentation')
  table.setAttribute('width', '100%')
  table.setAttribute('border', '0')
  table.setAttribute('cellspacing', '0')
  table.setAttribute('cellpadding', '0')
  // Raw attributes retain Office declarations and the legacy page-break spelling.
  table.setAttribute('style', 'width:100%;border-collapse:collapse;border:none;table-layout:fixed;mso-table-layout-alt:fixed;page-break-inside:avoid')
  const tableRow = table.insertRow()
  tableRow.setAttribute('style', 'page-break-inside:avoid')
  // Word can shrink percentage tag columns below a single label's width.
  // Equal point widths preserve the equation's center; nowrap keeps the tag intact.
  const sideWidth = Math.max(48, Array.from(label).length * 12)
  for (let index = 0; index < 3; index++) {
    const cell = tableRow.insertCell()
    const align = index === 2 ? 'right' : 'center'
    if (index !== 1) cell.setAttribute('width', String(Math.round(sideWidth * 4 / 3)))
    cell.setAttribute('valign', 'middle')
    cell.setAttribute('align', align)
    const width = index === 1 ? '' : `;width:${sideWidth}pt`
    const nowrap = index === 2 ? ';white-space:nowrap;mso-no-wrap:yes' : ''
    cell.setAttribute('style', `border:none;padding:0;vertical-align:middle;text-align:${align}${width}${nowrap}`)
    if (index === 2) cell.setAttribute('nowrap', 'nowrap')
    const paragraph = math.ownerDocument.createElement('p')
    paragraph.setAttribute('align', align)
    paragraph.setAttribute('style', `margin:0;text-align:${align};page-break-inside:avoid${index === 2 ? ';white-space:nowrap' : ''}`)
    if (index === 1) paragraph.appendChild(math.cloneNode(true))
    if (index === 2) paragraph.textContent = label
    cell.appendChild(paragraph)
  }
  return table
}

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
    if (math.getAttribute('display') === 'block') {
      const table = taggedEquation(math)
      if (table !== null) displayParagraph(math, table)
      else {
        const paragraph = clone.ownerDocument.createElement('p')
        paragraph.setAttribute('align', 'center')
        paragraph.appendChild(math.cloneNode(true))
        displayParagraph(math, paragraph)
      }
    }
  }
  return `<html><head><meta charset="utf-8"></head><body>${clone.innerHTML}</body></html>`
}
