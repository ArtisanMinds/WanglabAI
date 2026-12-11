import assert from 'node:assert/strict'
import { readFile } from 'node:fs/promises'
import { launchChromium } from '../../../../../../deploy/acceptance/chromium.mjs'

const css = await readFile(new URL('../../src/client/styles/agentGraph.css', import.meta.url), 'utf8')
const browser = await launchChromium()
try {
  const page = await browser.newPage({ viewport: { width: 320, height: 240 } })
  await page.setContent(`<!doctype html><style>
    body { margin: 0; --ds-transition-duration: 200ms; --ds-ease-in-out: ease-in-out;
      --dsw-alias-label-tertiary: #667; --dsw-alias-border-l2: #ddd; --color-neutral-500: #777; }
    ${css}
  </style><div style="position:fixed;left:8px;top:8px;width:300px;height:160px">
    <div id="card" class="lc-agent-card" style="left:0;top:0;width:200px">Agent</div>
  </div>`)
  const card = page.locator('#card')
  await card.evaluate(element => {
    element.dataset.enters = '0'
    element.dataset.leaves = '0'
    element.addEventListener('mouseenter', () => { element.dataset.enters = String(Number(element.dataset.enters) + 1) })
    element.addEventListener('mouseleave', () => { element.dataset.leaves = String(Number(element.dataset.leaves) + 1) })
  })
  const before = await card.boundingBox()
  assert.ok(before)
  const x = before.x + 100
  const y = before.y + before.height - 1
  for (let index = 0; index < 35; index += 1) {
    await page.mouse.move(x + index % 2, y)
    await page.waitForTimeout(8)
  }
  await page.waitForTimeout(700)
  const hover = await card.evaluate(element => ({
    enters: Number(element.dataset.enters),
    leaves: Number(element.dataset.leaves),
    rect: (() => {
      const { x, y, width, height } = element.getBoundingClientRect()
      return { x, y, width, height }
    })(),
    transform: getComputedStyle(element).transform,
    hovered: element.matches(':hover'),
  }))
  assert.deepEqual(hover, {
    enters: 1,
    leaves: 0,
    rect: before,
    transform: 'none',
    hovered: true,
  })
  console.log(JSON.stringify({ passed: true, hover }))
} finally {
  await browser.close()
}
