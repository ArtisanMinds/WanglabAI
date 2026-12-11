/** Run with `node --import tsx tests/client/stats-layout.browser.mjs` after the package Client build. */
import assert from 'node:assert/strict'
import { createRequire } from 'node:module'
import { mkdtemp, readFile, symlink, writeFile } from 'node:fs/promises'
import { dirname, join } from 'node:path'
import { fileURLToPath, pathToFileURL } from 'node:url'

const pkg = fileURLToPath(new URL('../../', import.meta.url))
const dsh = fileURLToPath(new URL('../../../../../', import.meta.url))
const repo = dirname(dirname(dsh))
const require = createRequire(join(dsh, 'package.json'))
const reactRequire = createRequire(join(pkg, 'package.json'))
const { createServer } = await import(pathToFileURL(require.resolve('vite')).href)
const { default: tsconfigPaths } = await import(pathToFileURL(require.resolve('vite-tsconfig-paths')).href)
const { launchChromium } = await import(pathToFileURL(join(repo, 'wangh/deploy/acceptance/chromium.mjs')).href)
let module
globalThis.window = { __ModuleLoader__: { load: value => { module = value } } }
eval(await readFile(join(pkg, 'lib/client.js'), 'utf8'))
delete globalThis.window
const css = Object.values(module.meta().stylesheets).map(style => style.text({})).join('\n')
const directory = await mkdtemp('/tmp/context-layout-browser-')
await symlink(join(dsh, 'node_modules'), join(directory, 'node_modules'))
await writeFile(join(directory, 'context.css'), css)
await writeFile(join(directory, 'index.html'), '<!doctype html><html><head><style>body{margin:0;font:13px Arial;--dsw-alias-bg-layer-1:#fff;--dsw-alias-bg-layer-2:#f3f4f8;--dsw-static-neutral-bluish-75:#f5f6fa;--dsw-alias-label-primary:#20232a;--dsw-alias-label-secondary:#68717c;--dsw-alias-border-l2:#e2e5eb;--dsw-alias-border-l3:#e2e5eb;--dsw-alias-border-l4:#d3d7df;--color-neutral-500:#737373;--color-blue-500:#3b82f6;--color-green-500:#22c55e;--color-purple-500:#a855f7;--color-teal-500:#14b8a6;--color-orange-500:#f97316;--color-slate-400:#94a3b8}#root{height:900px}button{font:inherit}*{box-sizing:border-box}</style></head><body><div id="root"></div><script type="module" src="/main.tsx"></script></body></html>')
await writeFile(join(directory, 'main.tsx'), `
import React from 'react'; import {createRoot} from 'react-dom/client';
import './context.css';
import native from '${dsh}/packages/client/ui-conversation/src/client/skeleton/ConversationRoot.module.css';
import {makeStatsContext} from '${pkg}/src/client/components/statsContext.tsx';
import {makeContextJumpButton} from '${pkg}/src/client/components/contextJump.tsx';
import {createContextSettings} from '${pkg}/src/client/settings.ts';
import {makeStatsTokens} from '${pkg}/src/client/components/statsTokens.tsx';
import {makeStatsTiming} from '${pkg}/src/client/components/statsTiming.tsx';
import {Donut} from '${pkg}/src/client/components/donut.tsx';
import {makeViewKit} from '${pkg}/src/client/viewkit.ts';
import {DICT_EN,DICT_ZH} from '${pkg}/src/client/i18n.ts';
const dict=location.search.includes('zh')?DICT_ZH:DICT_EN;
const t=(key,params={})=>Object.entries(params).reduce((s,[k,v])=>s.replaceAll('{'+k+'}',String(v)),dict[key]??key);
const kit=makeViewKit(t); const Stats=makeStatsContext(kit,()=>({usage:null,count:0,costRead:null}));
const ContextJump=makeContextJumpButton({},kit,createContextSettings());
const Tokens=makeStatsTokens(kit,Donut),Timing=makeStatsTiming(kit,Donut);
const huge=999999999999; const usage={uncachedInputTokens:huge,outputTokens:huge,cacheReadTokens:huge,cacheWriteTokens:huge};
createRoot(document.getElementById('root')).render(<div style={{display:'flex',height:'100%'}}>
<div style={{flex:'1 1 0',minWidth:0}} className={native.root} data-phase="active"><div className={native.body}><div className={native.scrollBody} data-conversation-scroll=""><div className="lc-root">
<ContextJump messageId="browser-test" />
<div className="lc-cols lc-head"><Stats counts={{turns:huge,steps:huge,skills:huge,injects:huge,compactions:huge,prunes:huge}} answers={huge} humanInputs={huge} files={{reads:huge,writes:huge,searches:huge,images:huge}} tools={[["very_long_tool_name",huge],["read",huge],["bash",huge]]} commands={{runs:huge,top:[["python3",huge],["git",huge]]}} locale={location.search.includes('zh')?'zh':'en'} /></div>
<div className="lc-cols lc-head"><Tokens usage={usage} current={{tokens:huge,window:huge}} breakdown={null}/><Timing timing={{wallMs:huge,ttftMs:huge/10,genMs:huge/2,calls:huge,toolsMs:huge/4,toolCalls:huge,tools:{},speedMs:1,speedTokens:huge}}/></div>
<div className="lc-cols lc-cols-main"><div className="lc-col flex-1 min-w-[min(360px,100%)]"><div className="lc-card">Context</div></div><div className="lc-col lc-col-browser flex-1 min-w-[min(360px,100%)]"><div className="lc-card">Files</div></div></div>
</div></div></div></div><aside id="files" style={{display:'none',width:400,flex:'none',background:'#eee'}}>Files</aside></div>);
`)
const server = await createServer({ root: directory, configFile: false, resolve: { alias: ['react', 'react-dom', 'react-dom/client', 'react/jsx-runtime', 'react/jsx-dev-runtime'].map(name => ({ find: new RegExp('^' + name + '$'), replacement: reactRequire.resolve(name) })) }, plugins: [tsconfigPaths({ projects: [join(dsh, 'tsconfig.base.json')] })], server: { host: '127.0.0.1', port: 0, fs: { allow: [directory, dsh] } } })
await server.listen()
const browser = await launchChromium()
const page = await browser.newPage({ viewport: { width: 1400, height: 1000 } })
const errors = []
page.on('pageerror', error => { errors.push(error.message) })
const results = []
try {
  for (const locale of ['en', 'zh']) {
    await page.goto(`http://127.0.0.1:${server.httpServer.address().port}/?${locale}`, { waitUntil: 'networkidle' })
    await page.reload({ waitUntil: 'networkidle' })
    await page.locator('.lc-core-kv').first().waitFor()
    for (const [width, files] of [[1400, false], [1000, true], [760, false], [559, false], [360, false], [260, false]]) {
      await page.setViewportSize({ width, height: 1000 })
      await page.locator('#files').evaluate((element, open) => { element.style.display = open ? 'block' : 'none' }, files)
      await page.waitForTimeout(80)
      const geometry = await page.evaluate(() => {
        const root = document.querySelector('.lc-root')
        const card = document.querySelector('.lc-head > .lc-card')
        const outside = [...document.querySelectorAll('.lc-core-kv > b, .lc-core-kv > i')].filter(element => {
          const parent = element.closest('.lc-core-kv').getBoundingClientRect(), rect = element.getBoundingClientRect()
          return rect.left < parent.left - 1 || rect.right > parent.right + 1
        }).map(element => element.textContent)
        const overflow=[...root.querySelectorAll('*')].filter(e=>e.getBoundingClientRect().right>root.getBoundingClientRect().right && getComputedStyle(e).visibility!=='hidden' && getComputedStyle(e).opacity!=='0').map(e=>({class:e.className,text:e.textContent.slice(0,40),right:e.getBoundingClientRect().right})); return { overflow,width: root.clientWidth, scroll: root.scrollWidth, card: card.getBoundingClientRect().width, outside,
          cards: [...document.querySelectorAll('.lc-head > .lc-card')].map(element => element.getBoundingClientRect().width),
          donutFill:getComputedStyle(document.querySelector('.lc-donut circle')).fill,donutFlex: getComputedStyle(document.querySelector('.lc-donut-row')).display }
      })
      if(geometry.scroll>geometry.width+1) await page.screenshot({path:join(directory,'overflow.png')}); assert.ok(geometry.card >= geometry.width - 24, JSON.stringify({ locale, width, files, geometry }))
      assert.ok(geometry.scroll <= geometry.width + 1, JSON.stringify({ locale, width, files, geometry }))
      assert.deepEqual(geometry.outside, [])
      assert.equal(geometry.donutFlex, 'flex'); assert.equal(geometry.donutFill,'none')
      assert.ok(geometry.cards.every(card => card >= Math.min(320, geometry.width - 24)))
      results.push({ locale, width, files, geometry })
      if (width === 1000) await page.screenshot({ path: join(directory, `files-open-${locale}.png`) })
      if (width === 360) await page.screenshot({ path: join(directory, `narrow-${locale}.png`) })
    }
  }
  for (const name of ['design-platform.css', 'embedded.css']) {
    await page.addStyleTag({ path: join(dsh, 'packages/client/ui-theme/src/styles', name) })
  }
  const button = page.getByRole('button', { name: '在上下文视图中查看此轮' })
  const colors = []
  for (const dark of [false, true]) {
    await page.locator('body').evaluate((body, on) => body.toggleAttribute('data-ds-dark-theme', on), dark)
    await page.mouse.move(0, 0)
    for (const hover of [false, true]) {
      if (hover) await button.hover()
      const ink = await button.evaluate(async el => {
        getComputedStyle(el).color
        await Promise.all(el.getAnimations().map(animation => animation.finished))
        return {
          color: getComputedStyle(el).color,
          fill: [...el.querySelectorAll('rect')].map(rect => getComputedStyle(rect).fill),
          background: getComputedStyle(el).backgroundColor,
        }
      })
      assert.deepEqual(ink.fill, [ink.color, ink.color, ink.color])
      if (hover) assert.notEqual(ink.background, 'rgba(0, 0, 0, 0)')
      else colors.push(ink.color)
    }
  }
  assert.notEqual(colors[0], colors[1])
  assert.deepEqual(errors, [])
  console.log(JSON.stringify({ directory, results, errors }, null, 2))
} finally { await browser.close(); await server.close() }
