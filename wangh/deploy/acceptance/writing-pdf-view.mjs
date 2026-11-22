import assert from 'node:assert/strict';
import { once } from 'node:events';
import { mkdtemp, rm } from 'node:fs/promises';
import { createServer as createHTTPServer } from 'node:http';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { fileURLToPath } from 'node:url';
import { svelte, vitePreprocess } from '@sveltejs/vite-plugin-svelte';
import { createServer as createViteServer } from 'vite';
import { launchChromium } from './chromium.mjs';

const root = fileURLToPath(new URL('../../../', import.meta.url));
const fixturePath = '/writing-pdf-view.js';
const fixtureModule = `
  import PDFViewer from '/src/lib/components/common/PDFViewer.svelte';
  import { createClassComponent } from 'svelte/legacy';
  import { writable } from 'svelte/store';
  import '/src/tailwind.css';

  const viewer = createClassComponent({
    component: PDFViewer,
    target: document.querySelector('#fixture'),
    context: new Map([['i18n', writable({ t: key => key })]]),
    props: {
      url: '/revision-1.pdf', documentId: 'project/main.tex', preserveViewOnReload: true, className: 'h-full w-full',
      onPageChange: progress => { window.pdfProgress = progress; },
    },
  });
  window.changePdf = (url, documentId = 'project/main.tex') => viewer.$set({ url, documentId });
  window.readyPdf = url => viewer.waitForDocument(url);
`;

async function generatePDFs(browser) {
  const page = await browser.newPage();
  try {
    const pdfs = new Map();
    for (const revision of [1, 2, 3, 4]) {
      await page.setContent(`<!doctype html><style>
        @page { size: letter; margin: 0; }
        body { margin: 0; }
        section { height: 11in; padding: .8in; box-sizing: border-box; break-after: page; font: 20pt sans-serif; }
        section:last-child { break-after: auto; }
      </style>${[1, 2, 3].map(number => `<section>Revision ${revision} page ${number}</section>`).join('')}`);
      pdfs.set(`/revision-${revision}.pdf`, await page.pdf({ preferCSSPageSize: true }));
    }
    return pdfs;
  } finally {
    await page.close();
  }
}

async function checkPDFView(browser, base, pdfs) {
  const page = await browser.newPage({ viewport: { width: 1000, height: 800 } });
  page.setDefaultTimeout(15_000);
  const errors = [];
  page.on('pageerror', error => errors.push(error.message));
  let retryRequests = 0;
  await page.route(`${base}/revision-*.pdf`, route => {
    const path = new URL(route.request().url()).pathname;
    if (path === '/revision-4.pdf' && ++retryRequests === 1) return route.fulfill({ status: 500 });
    return route.fulfill({ contentType: 'application/pdf', body: pdfs.get(path) });
  });
  await page.goto(base);
  await page.waitForFunction(() => typeof window.readyPdf === 'function');
  assert.equal(await page.evaluate(() => window.readyPdf('/revision-1.pdf')), true);
  const selectedPage = page.getByRole('spinbutton', { name: 'Page number' });
  await selectedPage.fill('2');
  await selectedPage.press('Enter');
  await page.getByRole('button', { name: 'Zoom in', exact: true }).click();
  await page.waitForFunction(() => window.pdfProgress?.page === 2);
  const progressAtPageTop = await page.evaluate(() => window.pdfProgress);
  assert.equal(progressAtPageTop.pageCount, 3);
  const scrollport = page.locator('.pdf-scrollport');
  await scrollport.evaluate(port => {
    const current = port.querySelector('[data-page-number="2"]').getBoundingClientRect();
    port.scrollBy(48, current.top - port.getBoundingClientRect().top + 212);
  });
  await page.waitForFunction(({ left, top }) => window.pdfProgress?.page === 2
    && window.pdfProgress.left > left && window.pdfProgress.top < top, progressAtPageTop);
  const view = () => scrollport.evaluate(port => {
    const node = port.querySelector('[data-page-number="2"]');
    return {
      zoom: document.querySelector('.pdf-scale').textContent,
      page: Number(document.querySelector('.pdf-page-input').value),
      left: port.scrollLeft,
      top: port.getBoundingClientRect().top - node.getBoundingClientRect().top,
    };
  });
  const before = await view();
  assert.equal(before.page, 2);
  assert.equal(before.zoom, '125%');
  assert.ok(before.top > 150 && before.left > 0, JSON.stringify(before));

  await page.evaluate(() => window.changePdf('/revision-2.pdf'));
  assert.equal(await page.evaluate(() => window.readyPdf('/revision-2.pdf')), true);
  await page.locator('.page[data-page-number="2"] .textLayer').getByText('Revision 2 page 2', { exact: true }).waitFor();
  const after = await view();
  assert.equal(after.page, before.page);
  assert.equal(after.zoom, before.zoom);
  assert.ok(Math.abs(before.left - after.left) <= 2, JSON.stringify({ before, after }));
  assert.ok(Math.abs(before.top - after.top) <= 2, JSON.stringify({ before, after }));
  assert.equal(await page.evaluate(() => window.readyPdf('/revision-1.pdf')), false);

  await page.evaluate(() => window.changePdf('/revision-4.pdf'));
  assert.equal(await page.evaluate(() => window.readyPdf('/revision-4.pdf')), false);
  await page.getByRole('button', { name: 'Retry' }).click();
  assert.equal(await page.evaluate(() => window.readyPdf('/revision-4.pdf')), true);
  assert.deepEqual(await view(), after);
  await page.evaluate(() => window.changePdf('/revision-3.pdf', 'another-project/main.tex'));
  assert.equal(await page.evaluate(() => window.readyPdf('/revision-3.pdf')), true);
  assert.equal(await selectedPage.inputValue(), '1');
  assert.equal(await page.locator('.pdf-scale').textContent(), '100%');
  assert.deepEqual(errors, []);
  console.log('PASS: PDF reload and retry preserve page, zoom, and scroll offsets. A different project resets the view.');
}

const cacheDir = await mkdtemp(join(tmpdir(), 'writing-pdf-view-'));
let vite, server, browser;
try {
  vite = await createViteServer({
    root, cacheDir, configFile: false, publicDir: false, appType: 'custom',
    resolve: { alias: { $lib: join(root, 'src/lib') } },
    optimizeDeps: { noDiscovery: true, exclude: ['svelte'] },
    server: { middlewareMode: true, hmr: false, ws: false, watch: null },
    plugins: [
      svelte({ configFile: false, preprocess: vitePreprocess(), prebundleSvelteLibraries: false,
        disableDependencyReinclusion: true, experimental: { disableSvelteResolveWarnings: true } }),
      {
        name: 'writing-pdf-view-fixture',
        resolveId: id => id === fixturePath ? '\0' + fixturePath : undefined,
        load: id => id === '\0' + fixturePath ? fixtureModule : undefined,
      },
    ],
  });
  server = createHTTPServer((request, response) => {
    if (request.url === '/') {
      response.writeHead(200, { 'Content-Type': 'text/html' });
      response.end(`<!doctype html><style>#fixture{width:640px;height:590px}</style>
        <div id="fixture"></div><script type="module" src="${fixturePath}"></script>`);
      return;
    }
    vite.middlewares(request, response, () => response.writeHead(404).end());
  });
  server.listen(0, '127.0.0.1');
  await once(server, 'listening');
  browser = await launchChromium();
  await checkPDFView(browser, `http://127.0.0.1:${server.address().port}`, await generatePDFs(browser));
} finally {
  try {
    await Promise.all([
      browser?.close(), vite?.close(),
      server?.listening ? new Promise((resolve, reject) => server.close(error => error ? reject(error) : resolve())) : undefined,
    ]);
  } finally {
    await rm(cacheDir, { recursive: true, force: true });
  }
}
