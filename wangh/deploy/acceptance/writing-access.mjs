import assert from 'node:assert/strict';
import { readFile } from 'node:fs/promises';
import { createHash, randomUUID } from 'node:crypto';
import JSZip from 'jszip';
import { launchChromium } from './chromium.mjs';

const [web, api = web] = process.argv.slice(2).map(value => new URL(value));
for (const origin of [web, api]) {
  assert.equal(origin?.hostname, '127.0.0.1', 'Pass the frontend and API URLs of an isolated loopback fixture');
}
const suffix = randomUUID().slice(0, 8);
const password = `Writing-acceptance-${suffix}!`;
const projects = '/api/v1/library/tex/projects';
const main = '\\documentclass{article}\n\\begin{document}\nWriting browser acceptance\n\\end{document}\n';
const makefile = 'all:\n\t@echo writing-fixture\n';
const dtx = '% Fixture for uploaded LaTeX documented source.\n';

async function request(endpoint, { method = 'GET', token, body, status = 200 } = {}) {
  const response = await fetch(new URL(endpoint, api), {
    method, headers: {
      ...(token ? { Authorization: `Bearer ${token}` } : {}),
      ...(body ? { 'Content-Type': 'application/json' } : {}),
    }, body: body && JSON.stringify(body),
  });
  const data = await response.json();
  assert.equal(response.status, status, `${method} ${endpoint}: ${JSON.stringify(data)}`);
  return data;
}

async function account(name, adminToken) {
  const email = `${name}-${suffix}@example.org`;
  const credentials = { email, password, name, role: 'user' };
  const result = await request(`/api/v1/auths/${adminToken ? 'add' : 'signup'}`, {
    method: 'POST', token: adminToken, body: credentials,
  });
  return adminToken ? request('/api/v1/auths/signin', { method: 'POST', body: { email, password } }) : result;
}

async function openWriting(browser, user, groupId) {
  const { version } = await request('/api/config', { token: user.token });
  await request('/api/v1/users/user/settings/update', { method: 'POST', token: user.token, body: { ui: { version } } });
  const page = await browser.newPage({ viewport: { width: 1440, height: 900 }, acceptDownloads: true });
  page.setDefaultTimeout(30_000);
  await page.addInitScript(token => {
    localStorage.token = token;
    localStorage.locale = 'en-US';
    localStorage.librarySidebarOpen = 'true';
  }, user.token);
  await page.goto(new URL(`/library/tex?group=${groupId}`, web).href, { waitUntil: 'domcontentloaded' });
  return page;
}

async function chooseFiles(page, menu, action, files) {
  await menu.click();
  const [picker] = await Promise.all([
    page.waitForEvent('filechooser'), page.getByRole('menuitem', { name: action, exact: true }).click(),
  ]);
  await picker.setFiles(files);
}

const browser = await launchChromium();
try {
  const adminToken = process.env.WRITING_ACCEPTANCE_ADMIN_TOKEN || (await account('admin')).token;
  const owner = await account('owner', adminToken);
  const reader = await account('reader', adminToken);
  const group = await request('/api/v1/library/admin/research-groups', {
    method: 'POST', token: adminToken,
    body: { name: `Writing acceptance ${suffix}`, pi_id: owner.id, user_ids: [reader.id] },
  });
  const project = await request(projects, {
    method: 'POST', token: owner.token,
    body: { title: 'Reader compile fixture', group_id: group.id, template_id: 'blank' },
  });
  await request(`${projects}/${project.id}/files?brief=true`, {
    method: 'PUT', token: owner.token,
    body: { path: 'main.tex', revision: project.files.find(file => file.path === 'main.tex').revision, content: main },
  });

  const ownerPage = await openWriting(browser, owner, group.id);
  await ownerPage.getByRole('table').getByRole('button', { name: project.title, exact: true }).click();
  const tree = ownerPage.getByRole('navigation', { name: 'Files', exact: true });
  const menu = tree.getByRole('button', { name: 'File actions', exact: true });
  const uploadFile = (name, contents) => ({ name, mimeType: 'text/plain', buffer: Buffer.from(contents) });
  await chooseFiles(ownerPage, menu, 'Upload files', [uploadFile('elsarticle.dtx', dtx)]);
  await tree.getByRole('button', { name: 'elsarticle.dtx', exact: true }).click();
  await ownerPage.locator('.cm-content').getByText(dtx.trim(), { exact: true }).waitFor();
  await menu.click();
  await ownerPage.getByRole('menuitem', { name: 'New folder', exact: true }).click();
  const folderDialog = ownerPage.getByRole('dialog');
  await folderDialog.getByRole('textbox').fill('doc');
  await folderDialog.getByRole('button', { name: 'Save', exact: true }).click();
  await tree.getByRole('button', { name: 'doc', exact: true, current: true }).waitFor();
  await chooseFiles(ownerPage, menu, 'Upload files', [uploadFile('makefile', makefile)]);
  await tree.getByRole('button', { name: 'makefile', exact: true }).and(tree.locator('[title="doc/makefile"]')).click();
  for (const [path, expected] of [['doc/makefile', makefile], ['elsarticle.dtx', dtx]]) {
    const source = await request(`${projects}/${project.id}/files?${new URLSearchParams({ path })}`, { token: owner.token });
    assert.equal(source.content, expected);
  }
  await ownerPage.getByRole('button', { name: 'Back to writing projects' }).click();
  const archive = new JSZip();
  for (const [path, content] of Object.entries({ 'main.tex': main, 'doc/makefile': makefile, 'elsarticle.dtx': dtx })) {
    archive.file(path, content, { createFolders: false });
  }
  await chooseFiles(ownerPage, ownerPage.getByRole('button', { name: 'Add project', exact: true }).first(), 'Upload files', {
    name: 'Imported writing project.zip', mimeType: 'application/zip', buffer: await archive.generateAsync({ type: 'nodebuffer' }),
  });
  await tree.getByRole('button', { name: 'elsarticle.dtx', exact: true }).click();
  await ownerPage.locator('.cm-content').getByText(dtx.trim(), { exact: true }).waitFor();
  await tree.getByRole('button', { name: 'doc', exact: true }).click();
  await tree.getByRole('button', { name: 'makefile', exact: true }).click();
  await ownerPage.locator('.cm-content').getByText('all:', { exact: true }).waitFor();

  const readerPage = await openWriting(browser, reader, group.id);
  await readerPage.getByRole('table').getByRole('button', { name: project.title, exact: true }).click();
  await readerPage.getByText('Read-only', { exact: true }).waitFor();
  const editor = readerPage.locator('.cm-content');
  assert.equal(await editor.getAttribute('contenteditable'), 'false');
  await editor.click();
  await readerPage.keyboard.press('Control+a');
  await readerPage.keyboard.type('Reader attempted edit');
  await readerPage.context().grantPermissions(['clipboard-read', 'clipboard-write'], { origin: web.origin });
  await readerPage.evaluate(() => navigator.clipboard.writeText('Reader attempted paste'));
  await readerPage.keyboard.press('Control+v');
  assert.match(await editor.innerText(), /Writing browser acceptance/);
  assert.doesNotMatch(await editor.innerText(), /Reader attempted/);
  assert.equal(await readerPage.getByRole('button', { name: 'Save', exact: true }).isDisabled(), true);
  assert.equal(await readerPage.getByRole('navigation', { name: 'Files', exact: true })
    .getByRole('button', { name: 'File actions', exact: true }).count(), 0);
  const [compile] = await Promise.all([
    readerPage.waitForResponse(response => response.url().endsWith(`${projects}/${project.id}/tools/compile`)
      && response.request().method() === 'POST'),
    readerPage.getByRole('button', { name: 'Compile', exact: true }).click(),
  ]);
  assert.equal(compile.status(), 200, compile.ok() ? undefined : await compile.text());
  assert.match(compile.headers()['content-type'], /^application\/pdf/);
  const preview = await fetch(new URL(`${projects}/${project.id}/tools/preview`, api), {
    method: 'POST', headers: { Authorization: `Bearer ${reader.token}`, 'Content-Type': 'application/json' },
    body: compile.request().postData(),
  });
  assert.equal(preview.status, 200);
  assert.equal(preview.headers.get('x-preview-key'), compile.headers()['x-preview-key']);
  const compiledPDF = Buffer.from(await preview.arrayBuffer());
  assert.equal(compiledPDF.subarray(0, 5).toString(), '%PDF-');
  await readerPage.locator('.textLayer').getByText('Writing browser acceptance', { exact: true }).waitFor();
  const [download] = await Promise.all([
    readerPage.waitForEvent('download'), readerPage.getByRole('button', { name: 'Download PDF', exact: true }).click(),
  ]);
  assert.equal(download.suggestedFilename(), `${project.title}.pdf`);
  const digest = bytes => createHash('sha256').update(bytes).digest('hex');
  assert.equal(digest(await readFile(await download.path())), digest(compiledPDF));
  const saved = await request(`${projects}/${project.id}/files?path=main.tex`, { token: reader.token });
  assert.equal(saved.content, main);
  await request(`${projects}/${project.id}/files?brief=true`, {
    method: 'PUT', token: reader.token, status: 403,
    body: { path: 'main.tex', revision: saved.revision, content: 'Reader attempted edit' },
  });
  console.log('PASS: editor file-tree upload and ZIP import, reader edit denial, real LaTeX preview, and PDF download');
} catch (error) {
  for (const context of browser.contexts()) {
    for (const page of context.pages()) console.error(page.url(), (await page.locator('body').innerText()).slice(0, 2000));
  }
  throw error;
} finally {
  await browser.close();
}
