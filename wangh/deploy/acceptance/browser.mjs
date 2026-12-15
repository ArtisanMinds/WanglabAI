/** Full OpenWebUI host acceptance against an isolated, mock-provider identity. */
import fs from 'node:fs';
import path from 'node:path';
import assert from 'node:assert/strict';
import { launchChromium } from './chromium.mjs';

const args = Object.fromEntries(process.argv.slice(2).reduce((pairs, value, index, all) => {
  if (value.startsWith('--')) pairs.push([value.slice(2), all[index + 1]]);
  return pairs;
}, []));
assert(args.identity && args.output, 'Usage: browser.mjs --identity FILE --output DIR --phase baseline|candidate [--suite core|full|workspace|layout|followup|followup-files|reference|assembled-repair|assembled-current|plugin-chunks]');
const phase = args.phase ?? 'candidate';
assert(['baseline', 'candidate'].includes(phase), 'Unknown phase');
const suite = args.suite ?? 'full';
assert(['core', 'full', 'workspace', 'layout', 'followup', 'followup-files', 'reference', 'assembled-repair', 'assembled-current', 'plugin-chunks'].includes(suite), 'Unknown suite');
const identity = JSON.parse(fs.readFileSync(args.identity, 'utf8'));
assert.equal(identity.fixtureOnly, true, 'identity.fixtureOnly must explicitly attest an isolated mock-provider fixture');
assert(typeof identity.token === 'string' && identity.token.length > 0, 'Fixture token missing');
const origin = new URL(identity.origin).origin;
const output = path.resolve(args.output);
fs.mkdirSync(output, { recursive: true, mode: 0o700 });
const report = { phase, suite, started: new Date().toISOString(), steps: [], requests: [], consoleErrors: [], pageErrors: [], pageErrorDetails: [], measurements: {}, screenshots: [] };
const clean = value => String(value).replaceAll(identity.token, '[redacted]').replace(/Bearer\s+\S+/gi, 'Bearer [redacted]');
const safePath = value => {
  try { const url = new URL(value); return url.origin === origin ? url.pathname : `${url.protocol}//${url.hostname}${url.pathname}`; }
  catch { return '[invalid URL]'; }
};
const save = () => fs.writeFileSync(path.join(output, 'report.json'), JSON.stringify(report, null, 2), { mode: 0o600 });
const browser = await launchChromium({ executablePath: args.chromium,
  args: [`--unsafely-treat-insecure-origin-as-secure=${origin}`] });
let page;
let frame;
let firstChatId;
const contexts = [];
const admissionReads = new WeakMap();
const anonymousIds = new Map();
const anonymous = value => {
  if (typeof value !== 'string' && typeof value !== 'number') return undefined;
  if (!anonymousIds.has(value)) anonymousIds.set(value, `id-${anonymousIds.size + 1}`);
  return anonymousIds.get(value);
};
const editorFor = target => target.locator('[data-composer-input][contenteditable="true"]');
async function clearFixtureDraft() {
  const editor = editorFor(frame);
  await editor.click();
  await editor.press('ControlOrMeta+a');
  await editor.press('Backspace');
  await frame.waitForFunction(() => document.querySelector('[data-composer-input]')?.innerText.trim() === '');
}
const activeFrame = () => page.locator('iframe[data-dsh-conversation]');
const shot = async name => {
  const filename = `${phase}-${name}.png`;
  await page.screenshot({ path: path.join(output, filename), fullPage: true, animations: 'disabled' });
  report.screenshots.push(filename);
  return filename;
};
async function newContext({ clockSkewMs = 0 } = {}) {
  const context = await browser.newContext({ viewport: { width: 1440, height: 1000 }, locale: 'en-US', colorScheme: 'light' });
  contexts.push(context);
  await context.addCookies([{ name: 'token', value: identity.token, url: origin, httpOnly: true, sameSite: 'Lax' }]);
  await context.addInitScript(({ token }) => {
    if (window.top !== window) return;
    localStorage.setItem('token', token);
    localStorage.setItem('locale', 'en-US');
    localStorage.setItem('sidebar', 'true');
    localStorage.setItem('theme', 'light');
  }, { token: identity.token });
  if (clockSkewMs) await context.addInitScript(skew => {
    window.__acceptanceRealNow = Date.now.bind(Date);
    window.__acceptanceClockSkew = skew;
    Date.now = () => window.__acceptanceRealNow() + window.__acceptanceClockSkew;
  }, clockSkewMs);
  if (suite === 'plugin-chunks') await context.addInitScript(() => {
    if (window.top !== window) return;
    const trace = window.__acceptanceNativeHome = { samples: 0, visibleHistoryHeroFrames: 0, observedHeroFrames: [], violations: [], readiness: [],
      operation: sessionStorage.getItem('acceptance-operation') ?? 'cold-navigation', intentionalBlank: false };
    window.addEventListener('message', event => {
      const element = document.querySelector('iframe[data-dsh-conversation]');
      if (event.origin !== window.origin || event.source !== element?.contentWindow
        || !['wangh:dsh:ready', 'wangh:dsh:chat-rebound', 'wangh:dsh:runtime-state'].includes(event.data?.type)) return;
      trace.readiness.push({ atMs: performance.now(), operation: trace.operation, type: event.data.type,
        ready: event.data.ready, nativePhase: element.contentDocument?.querySelector('[data-phase], [data-content-phase]')?.getAttribute('data-phase')
          ?? element.contentDocument?.querySelector('[data-content-phase]')?.getAttribute('data-content-phase') });
    });
    const sample = () => {
      trace.samples++;
      const element = document.querySelector('iframe[data-dsh-conversation]');
      const style = element && getComputedStyle(element);
      const visible = element && element.getBoundingClientRect().height > 0 && !element.closest('[inert]')
        && style.visibility === 'visible' && style.display !== 'none' && !element.classList.contains('invisible');
      if (visible && location.pathname.startsWith('/c/')) {
        const hero = element.contentDocument?.querySelector('[data-phase="hero"], [data-content-phase="hero"]');
        if (hero && hero.getBoundingClientRect().height > 0 && element.contentWindow.getComputedStyle(hero).visibility === 'visible') {
          const observation = { atMs: performance.now(), intentionalBlank: trace.intentionalBlank,
            operation: trace.operation,
            hostBusy: element.closest('[data-dsh-surface]')?.getAttribute('aria-busy'),
            workspaceMatchesRoute: element.contentWindow.__WANGH_WORKSPACE__?.chatId === location.pathname.slice(3),
            nativePhase: hero.getAttribute('data-phase') ?? hero.getAttribute('data-content-phase'),
            heroText: hero.textContent.slice(0, 100) };
          trace.observedHeroFrames.push(observation);
          if (!trace.intentionalBlank) {
            trace.visibleHistoryHeroFrames++;
            trace.violations.push(observation);
          }
        }
      }
      requestAnimationFrame(sample);
    };
    requestAnimationFrame(sample);
  });
  const target = await context.newPage();
  target.setDefaultTimeout(15000);
  const welcome = target.getByRole('button', { name: /^(Okay, Let['’]s Go!|好的，让我们开始吧！)$/ });
  await target.addLocatorHandler(welcome, async () => { await welcome.click(); });
  target.on('console', message => {
    if (message.type() === 'error') report.consoleErrors.push(clean(message.text()));
    if (message.type() === 'warning' && /generation|stream|socket|surrogate|reconnect|transport/i.test(message.text()))
      (report.connectionWarnings ??= []).push({ atMs: performance.now(), message: clean(message.text()) });
  });
  target.on('pageerror', error => {
    report.pageErrors.push(clean(error.message));
    report.pageErrorDetails.push({ message: clean(error.message), stack: clean(error.stack),
      url: safePath(target.url()), step: report.steps.at(-1)?.name });
  });
  const requests = new WeakMap();
  target.on('request', request => {
    const entry = { method: request.method(), path: safePath(request.url()), resourceType: request.resourceType(), startMs: performance.now() };
    requests.set(request, entry);
    report.requests.push(entry);
  });
  target.on('response', response => {
    const entry = requests.get(response.request());
    if (entry) { entry.status = response.status(); entry.responseMs = performance.now() - entry.startMs; }
    if (entry?.resourceType === 'document' && /\/preview\/dsh\/?$/.test(new URL(response.url()).pathname)) {
      entry.contentEncoding = response.headers()['content-encoding'] ?? null;
      entry.contentLength = response.headers()['content-length'] ?? null;
    }
    if (entry && /\/api\/session[/.]prompt$/.test(new URL(response.url()).pathname)
      && response.request().method() === 'POST') {
      const headers = response.headers();
      entry.contentEncoding = headers['content-encoding'] ?? null;
      entry.contentLength = headers['content-length'] ?? null;
      const reading = response.json().then(envelope => {
        const result = envelope.result;
        const admission = { status: response.status(), ok: result?.ok === true,
          ...(result?.error ? { code: clean(result.error.code), message: clean(result.error.message) } : {}) };
        (report.admissions ??= []).push(admission);
        return admission;
      }, error => {
        entry.bodyReadError = clean(error.message);
        return { status: response.status(), ok: false, code: 'browser-response-body-unavailable', message: clean(error.message) };
      });
      admissionReads.set(response, reading);
    }
  });
  target.on('requestfailed', request => {
    const entry = requests.get(request);
    if (entry) entry.failure = clean(request.failure()?.errorText ?? 'Request failed');
  });
  target.on('websocket', socket => {
    const trace = (direction, event) => {
      try {
        const message = JSON.parse(String(event.payload));
        const snapshotIn = (value, depth = 0) => {
          if (!value || typeof value !== 'object' || depth > 5) return null;
          if (value.type === 'snapshot') return value;
          for (const key of ['value', 'data', 'result', 'payload', 'frame']) {
            const found = snapshotIn(value[key], depth + 1); if (found) return found;
          }
          return null;
        };
        const opening = snapshotIn(message);
        const namedArgs = message.payload?.args ?? message.args;
        const metadata = { atMs: performance.now(), direction, path: safePath(socket.url()),
          type: typeof message.type === 'string' ? message.type : undefined,
          method: typeof message.method === 'string' ? message.method
            : (typeof message.endpoint === 'string' ? message.endpoint : undefined),
          rpc: anonymous(message.rpcId), stream: anonymous(message.streamId ?? message.channelId),
          ...(direction === 'sent' && namedArgs && !Array.isArray(namedArgs) && typeof namedArgs === 'object'
            ? { argumentNames: Object.keys(namedArgs), nativeSession: anonymous(namedArgs.request?.address?.sessionId) } : {}),
          snapshot: Boolean(opening),
          ...(opening ? { serverTime: typeof opening.serverTime === 'number' ? opening.serverTime : null } : {}) };
        (report.websocket ??= []).push(metadata);
      } catch {
        (report.websocket ??= []).push({ atMs: performance.now(), direction, path: safePath(socket.url()), unparsed: true });
      }
    };
    socket.on('framesent', event => trace('sent', event));
    socket.on('framereceived', event => trace('received', event));
    socket.on('close', () => (report.socketEvents ??= []).push({ atMs: performance.now(), path: safePath(socket.url()), kind: 'close' }));
    socket.on('socketerror', error => (report.socketEvents ??= []).push({ atMs: performance.now(), path: safePath(socket.url()), kind: 'error', message: clean(error) }));
  });
  return target;
}
async function ready(expectedChatId) {
  await activeFrame().waitFor({ state: 'attached', timeout: 60000 });
  await page.waitForFunction(expected => {
    const element = document.querySelector('iframe[data-dsh-conversation]');
    if (!element || element.closest('[inert]') || element.classList.contains('invisible')
      || element.closest('[data-dsh-surface]')?.getAttribute('aria-busy') !== 'false') return false;
    const doc = element.contentDocument;
    if (!doc?.body || doc.URL === 'about:blank' || doc.URL !== element.src) return false;
    const editor = doc.querySelector('[data-composer-input][contenteditable="true"]');
    return editor && editor.getAttribute('aria-disabled') !== 'true' && editor.getBoundingClientRect().height > 0
      && (!expected || element.contentWindow.__WANGH_WORKSPACE__?.chatId === expected
        || element.contentWindow.__DSH_SESSION_ID__ === expected);
  }, expectedChatId ?? null, { timeout: 60000 });
  assert.equal(await page.locator('[data-dsh-surface] .surface-error').count(), 0, 'Host conversation error visible');
  const handle = await activeFrame().elementHandle();
  const target = await handle.contentFrame();
  assert(target, 'Resident frame missing');
  await editorFor(target).waitFor({ state: 'visible' });
  assert.equal(await editorFor(target).isEditable(), true, 'Composer is not editable');
  (report.readyEvents ??= []).push({ atMs: performance.now(), chat: anonymous(expectedChatId), editable: true });
  return target;
}
async function dismissWelcome() {
  const button = page.getByRole('button', { name: /^(Okay, Let['’]s Go!|好的，让我们开始吧！)$/ });
  if (await button.isVisible()) await button.click();
}
async function clickNew(name) {
  const previous = await page.evaluate(() => {
    const element = document.querySelector('iframe[data-dsh-conversation]');
    return { session: element?.contentWindow?.__DSH_SESSION_ID__ ?? null,
      blank: location.pathname === '/' && !element?.contentDocument?.querySelector('[data-chat-flow-kind="user"]') };
  });
  const start = await page.evaluate(() => performance.now());
  await page.getByRole('button', { name: /^(New Chat|新建聊天|新对话)$/ }).filter({ visible: true }).first().click();
  await page.waitForFunction(old => {
    const element = document.querySelector('iframe[data-dsh-conversation]');
    const session = element?.contentWindow?.__DSH_SESSION_ID__;
    return session && (old.blank || session !== old.session);
  }, previous, { timeout: 60000 });
  frame = await ready();
  assert.equal(await frame.locator('[data-chat-flow-kind="user"]').count(), 0, 'New Chat retained old user messages');
  report.measurements[name] = { ms: await page.evaluate(() => performance.now()) - start,
    from: 'visible New Chat button click', to: 'blank conversation, host aria-busy=false, no inert ancestor, editable composer',
    alreadyBlankBeforeClick: previous.blank };
}
async function step(name, action) {
  const entry = { name, status: 'running' };
  report.steps.push(entry);
  save();
  const start = performance.now();
  try {
    const result = await action();
    entry.status = 'passed';
    if (result !== undefined) entry.detail = result;
  } catch (error) {
    entry.status = 'failed';
    entry.error = clean(error.stack ?? error);
    try { entry.screenshot = await shot(`failed-${name}`); }
    catch (screenshotError) { entry.screenshotError = clean(screenshotError.message); }
    process.stderr.write(`FAIL ${name}: ${clean(error.message)}\n`);
    entry.recovery = [];
    try {
      if (await page.locator('.settings-modal').isVisible()) {
        await page.locator('.settings-modal').getByRole('button', { name: /Close settings modal|关闭设置/ }).click({ timeout: 3000 });
        entry.recovery.push('closed settings');
      }
      const handle = await activeFrame().elementHandle({ timeout: 3000 });
      frame = await handle?.contentFrame();
      if (frame) {
        await frame.locator('body').press('Escape', { timeout: 3000 });
        if (await editorFor(frame).isEditable()) await clearFixtureDraft();
        entry.recovery.push('dismissed overlays and cleared fixture draft');
      }
      if (name === 'narrow-viewport-large-text') {
        await page.setViewportSize({ width: 1440, height: 1000 });
        await openSettings();
        await selectSetting('ui-scale-label', '100%');
        await closeSettings();
        entry.recovery.push('restored standard viewport and text scale');
      }
    } catch (recoveryError) {
      entry.recoveryError = clean(recoveryError.message);
    }
    if (await page.locator('[data-dsh-surface] .surface-error').count()) {
      throw new Error(`Host conversation failed during ${name}; remaining dependent steps were not run`);
    }
  } finally {
    entry.durationMs = performance.now() - start;
    save();
  }
  return entry.status === 'passed';
}
async function openSettings() {
  if (!await page.locator('.settings-modal').isVisible()) {
    await page.getByRole('img', { name: /^(Open User Profile Menu|打开用户菜单|打开用户资料菜单|打开个人资料菜单)$/ }).filter({ visible: true }).first().click();
    await page.getByRole('menuitem', { name: /^(Settings|设置)$/ }).click();
  }
  await page.locator('.settings-modal').waitFor({ state: 'visible' });
  const general = page.getByRole('tab', { name: /^(General|通用|常规)$/ });
  if (await general.count()) await general.click();
  await page.locator('#tab-general').waitFor({ state: 'visible' });
}
async function closeSettings() {
  await page.locator('.settings-modal').getByRole('button', { name: /Close settings modal|关闭设置/ }).click();
  await page.locator('.settings-modal').waitFor({ state: 'hidden' });
  frame = await ready();
}
async function selectSetting(id, name) {
  await page.locator(`#tab-general [role="group"][aria-labelledby="${id}"]`).getByRole('button', { name, exact: true }).click();
}
async function waitReply(marker) {
  await frame.locator('[data-chat-flow]').first().getByText(marker, { exact: false }).first().waitFor({ state: 'visible', timeout: 60000 });
  await frame.getByRole('button', { name: /^(Stop|Stop generating|停止|停止生成)$/ }).waitFor({ state: 'hidden', timeout: 60000 });
  await frame.locator('[data-chat-running]').waitFor({ state: 'hidden', timeout: 60000 });
}
async function sendPrompt() {
  const pending = page.waitForResponse(response => /\/api\/session[/.]prompt$/.test(new URL(response.url()).pathname)
    && response.request().method() === 'POST', { timeout: 20000 });
  void pending.catch(() => {});
  await frame.getByRole('button', { name: /^(Send message|发送消息)$/ }).click();
  const response = await pending;
  assert.equal(response.status(), 200, 'Prompt transport failed');
  const admission = await admissionReads.get(response);
  assert.equal(admission?.ok, true, `Prompt rejected: ${admission?.code ?? 'unknown'}: ${admission?.message ?? 'missing RPC success'}`);
}

async function historyClick(id, name) {
  await page.evaluate(() => {
    const element = document.querySelector('iframe[data-dsh-conversation]');
    window.__acceptanceFrame = element;
    window.__acceptanceWindow = element.contentWindow;
    window.__acceptanceDocument = element.contentDocument;
  });
  const start = await page.evaluate(() => performance.now());
  await page.locator(`a[href="/c/${id}"]:visible`).first().click();
  await page.waitForURL(`**/c/${id}`);
  frame = await ready(id);
  await frame.getByText(identity.replyMarker, { exact: false }).first().waitFor({ state: 'visible', timeout: 60000 });
  const same = await page.evaluate(() => {
    const element = document.querySelector('iframe[data-dsh-conversation]');
    return element === window.__acceptanceFrame && element.contentWindow === window.__acceptanceWindow && element.contentDocument === window.__acceptanceDocument;
  });
  assert(same, 'History switching replaced the resident iframe/document');
  report.measurements[name] = { ms: await page.evaluate(() => performance.now()) - start, residentIframeRetained: same,
    to: 'host aria-busy=false, no inert ancestor, editable composer, real reply marker visible' };
}
async function menuCapture(name, trigger) {
  await trigger.click();
  const menu = frame.getByRole('menu').filter({ visible: true }).first();
  await menu.waitFor();
  const box = await menu.boundingBox();
  const iframeBox = await activeFrame().boundingBox();
  assert(box && iframeBox && box.x >= iframeBox.x && box.y >= iframeBox.y
    && box.x + box.width <= iframeBox.x + iframeBox.width + 1
    && box.y + box.height <= iframeBox.y + iframeBox.height + 1, `${name} menu is clipped by iframe edges`);
  const styles = await menu.evaluate(element => {
    const style = getComputedStyle(element);
    return { radius: style.borderRadius, shadow: style.boxShadow, fontWeight: style.fontWeight };
  });
  await shot(`menu-${name}`);
  await trigger.click();
  await menu.waitFor({ state: 'hidden' });
  await trigger.click();
  await menu.waitFor();
  await frame.locator('body').press('Escape');
  await menu.waitFor({ state: 'hidden' });
  return { ...styles, box };
}
async function changeTheme(name, dark) {
  await openSettings();
  await selectSetting('theme-setting', name);
  await closeSettings();
  await frame.waitForFunction(expected => document.body.hasAttribute('data-ds-dark-theme') === expected, dark);
}
async function attachmentMenuAndSlashText() {
  const editor = editorFor(frame);
  const launcher = frame.getByRole('button', { name: /^(Add attachments|添加附件)$/ });
  const chooserChecks = [];
  for (const [name, folder] of [[/^(Upload files|上传文件)$/, false], [/^(Upload folder|上传文件夹)$/, true]]) {
    await launcher.click();
    const chosen = page.waitForEvent('filechooser');
    await frame.getByRole('menu').filter({ visible: true }).first().getByRole('menuitem', { name }).click();
    const chooser = await chosen;
    assert.equal(await chooser.element().evaluate(element => element.hasAttribute('webkitdirectory')), folder);
    assert(chooser.isMultiple(), 'Attachment chooser should support multiple files');
    if (!folder) await chooser.setFiles([]);
    chooserChecks.push({ folder, opened: true, multiple: true });
  }
  const draft = 'Keep this draft while opening attachments';
  await editor.fill(draft);
  await editor.press('End');
  await editor.press('Shift+ArrowLeft');
  const selected = await editor.evaluate(() => getSelection()?.toString());
  await launcher.click();
  const menu = frame.getByRole('menu').filter({ visible: true }).first();
  await menu.getByRole('menuitem', { name: /^(Upload files|上传文件)$/ }).waitFor();
  await menu.getByRole('menuitem', { name: /^(Upload folder|上传文件夹)$/ }).waitFor();
  assert.equal(await menu.getByRole('menuitem').count(), 2, 'Attachment menu should contain only files and folders');
  await shot('plus-menu');
  await editor.press('Escape');
  await menu.waitFor({ state: 'hidden' });
  assert.equal(await editor.innerText(), draft, 'Opening attachments changed the draft');
  assert.equal(await editor.evaluate(() => getSelection()?.toString()), selected, 'Opening attachments changed the selection');
  await clearFixtureDraft();
  const placeholder = await editor.getAttribute('aria-label');
  assert(!/\/|commands|指令/.test(placeholder ?? ''), 'Composer placeholder still advertises slash commands');
  await editor.pressSequentially('/');
  await frame.evaluate(() => new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve))));
  assert.equal(await frame.getByRole('listbox').filter({ visible: true }).count(), 0, 'Typing slash opened a command menu');
  assert.equal(await editor.innerText(), '/');
  await shot('slash-plain-text');
  await clearFixtureDraft();
  return { chooserChecks, slashIsPlainText: true, placeholder,
    draftPreserved: true, selectionPreserved: true };
}
async function folderScopeDraftFlow() {
  const selector = frame.getByRole('button', { name: /^(Choose workspace|选择工作区)$/ });
  await selector.waitFor({ state: 'visible' });
  const placement = await selector.evaluate(element => ({ inComposerCard: Boolean(element.closest('[data-composer-card]')),
    bottom: element.getBoundingClientRect().bottom,
    composerTop: document.querySelector('[data-composer-card]')?.getBoundingClientRect().top }));
  assert.equal(placement.inComposerCard, false, 'Folder selector belongs above the composer, outside its toolbar');
  assert(placement.bottom <= placement.composerTop + 1, 'Folder selector is not above the composer');
  await frame.locator('button[data-mode]').click();
  await frame.getByRole('menuitem', { name: /^Work/ }).click();
  await frame.locator('button[data-mode="standard"]').waitFor();
  await attachmentMenuAndSlashText();
  const permission = frame.getByRole('button', { name: /^(Access mode, current:|访问模式)/ });
  await permission.click();
  await frame.getByRole('menuitem', { name: /^(Read only|只读)/ }).click();
  await frame.getByRole('button', { name: /^(Access mode, current: Read only|访问模式.*只读)/ }).waitFor();
  const draft = 'Folder scope draft must survive rebinding';
  const pending = smallFiles()[0];
  await editorFor(frame).fill(draft);
  assert.equal(await frame.locator(`[data-composer-card] div[title="${pending.name}"]`).count(), 0,
    'Fresh scope test already has a pending fixture attachment');
  await frame.locator('[data-composer-card] input[type="file"]:not([webkitdirectory])').setInputFiles([pending]);
  await frame.waitForFunction(() => !document.querySelector('[data-composer-card] [role="progressbar"]'));
  assert.equal(await frame.locator(`[data-composer-card] div[title="${pending.name}"]`).count(), 1,
    'Initial attachment upload did not create exactly one pending card');
  const initialMode = await frame.locator('button[data-mode]').getAttribute('data-mode');
  const initialPermission = await permission.getAttribute('aria-label');
  assert(!await frame.evaluate(() => window.__WANGH_WORKSPACE__?.folderId), 'Draft must initially use no folder');
  await selector.click();
  const menu = frame.getByRole('menu').filter({ visible: true }).first();
  const folderItem = menu.getByRole('menuitem', { name: new RegExp(identity.folderName ?? 'Acceptance Workspace') });
  await folderItem.waitFor();
  await folderItem.click();
  await readyFolder(identity.folderId);
  await frame.waitForFunction(() => !document.querySelector('[data-composer-card] [role="progressbar"]'));
  await shot('folder-new-bound');
  (report.measurements.folderCarry ??= []).push({ folder: identity.folderName,
    attachmentCount: await frame.locator(`[data-composer-card] div[title="${pending.name}"]`).count(),
    mode: await frame.locator('button[data-mode]').getAttribute('data-mode'),
    permission: await permission.getAttribute('aria-label') });
  assert.equal(await editorFor(frame).innerText(), draft, 'Folder rebinding discarded draft');
  assert.equal(await frame.locator(`[data-composer-card] div[title="${pending.name}"]`).count(), 1,
    'Folder rebinding duplicated or dropped the pending attachment');
  await frame.locator(`[data-composer-card] div[title="${pending.name}"]`).waitFor({ state: 'visible' });
  assert.equal(await frame.locator('button[data-mode]').getAttribute('data-mode'), initialMode, 'Folder rebinding changed Chat/Work mode');
  assert.equal(await permission.getAttribute('aria-label'), initialPermission, 'Folder rebinding changed permission');
  await selector.click();
  await frame.getByRole('menu').filter({ visible: true }).first().getByRole('menuitem', { name: /^(No folder|无文件夹)$/ }).click();
  await readyFolder(null);
  await frame.waitForFunction(() => !document.querySelector('[data-composer-card] [role="progressbar"]'));
  report.measurements.folderCarry.push({ folder: null,
    attachmentCount: await frame.locator(`[data-composer-card] div[title="${pending.name}"]`).count(),
    mode: await frame.locator('button[data-mode]').getAttribute('data-mode'),
    permission: await permission.getAttribute('aria-label') });
  assert.equal(await editorFor(frame).innerText(), draft, 'Returning to default folder discarded draft');
  assert.equal(await frame.locator(`[data-composer-card] div[title="${pending.name}"]`).count(), 1,
    'Returning to default folder duplicated or dropped the pending attachment');
  await frame.locator(`[data-composer-card] div[title="${pending.name}"]`).waitFor({ state: 'visible' });
  assert.equal(await frame.locator('button[data-mode]').getAttribute('data-mode'), initialMode, 'Returning to default folder changed Chat/Work mode');
  assert.equal(await permission.getAttribute('aria-label'), initialPermission, 'Returning to default folder changed permission');
  for (const [label, dark] of [['Light', false], ['Dark', true]]) {
    await changeTheme(label, dark);
    const controls = await frame.locator('[data-composer-card] button').evaluateAll(elements => elements.filter(element => {
      const rect = element.getBoundingClientRect();
      const label = element.getAttribute('aria-label') ?? '';
      return rect.height > 0 && (element.hasAttribute('data-mode')
        || /^(Add attachments|添加附件|Access mode, current:|访问模式|Plan mode on, press to turn off|计划模式已开启|Extensions|拓展|Select model, current|选择模型|Send message|发送消息)/.test(label));
    }).map(element => ({ label: element.getAttribute('aria-label') ?? element.textContent.trim(),
      y: element.getBoundingClientRect().y, height: element.getBoundingClientRect().height })));
    report.measurements[`folderToolbar${label}`] = controls;
    const centers = controls.map(control => control.y + control.height / 2);
    assert(Math.max(...centers) - Math.min(...centers) <= 4, 'Composer toolbar wraps across multiple rows');
    await shot(`folder-toolbar-${label.toLowerCase()}`);
  }
  await editorFor(frame).fill(`${identity.prompt ?? 'host-acceptance-marker prompt'} folder lock`);
  await sendPrompt();
  if (await frame.locator('[data-chat-running]').count()) {
    await frame.getByRole('button', { name: /^(Extensions|拓展)$/ }).click();
    const extensions = frame.getByRole('menu').filter({ visible: true }).first();
    const tools = await extensions.locator('[role="menuitem"][aria-pressed]').evaluateAll(elements => elements.map(element => ({
      text: element.textContent.trim(), disabled: element.getAttribute('aria-disabled') === 'true'
        || element.hasAttribute('disabled'),
    })));
    const stillRunning = await frame.locator('[data-chat-running]').count() > 0;
    report.measurements.busyExtensions = { observedDuringRun: stillRunning, items: tools };
    if (stillRunning) {
      assert(tools.length > 0, 'No extension toggle was observed during the running prompt');
      assert(tools.every(tool => tool.disabled), 'Extension capability could be changed during a running prompt');
    }
    await editorFor(frame).press('Escape');
  } else report.measurements.busyExtensions = { observedDuringRun: false };
  await waitReply(identity.replyMarker);
  await selector.waitFor({ state: 'hidden' });
  await page.waitForURL('**/c/**');
  const chatId = new URL(page.url()).pathname.split('/c/')[1];
  const title = 'Host acceptance conversation';
  await page.locator(`a[href="/c/${chatId}"]:visible`).first().getByText(title, { exact: true }).waitFor({ timeout: 60000 });
  const persisted = await page.request.get(`${origin}/api/v1/chats/${chatId}`, { headers: { Authorization: `Bearer ${identity.token}` } });
  assert.equal(persisted.status(), 200, 'Could not inspect fixture title persistence');
  const persistedChat = await persisted.json();
  assert.equal(persistedChat.title ?? persistedChat.chat?.title, title, 'Generated title was not persisted');
  report.measurements.generatedTitle = { expected: title, sidebar: true, persisted: true,
    browserTitle: await page.title() };
  return { placement, initialMode, initialPermission, planPreserved: true, draftPreserved: true,
    attachmentPreserved: true, selectorHiddenAfterFirstPrompt: true };
}
async function readyFolder(folderId) {
  await page.waitForFunction(({ folderId, label }) => {
    const element = document.querySelector('iframe[data-dsh-conversation]');
    const host = element?.contentWindow;
    const doc = element?.contentDocument;
    const binding = host?.__WANGH_WORKSPACE__;
    const picker = doc?.querySelector('button[aria-label="Choose workspace"], button[aria-label="选择工作区"]');
    const editor = doc?.querySelector('[data-composer-input][contenteditable="true"]');
    return element && !element.closest('[inert]') && !element.classList.contains('invisible')
      && element.closest('[data-dsh-surface]')?.getAttribute('aria-busy') === 'false'
      && binding?.folderId === folderId && binding.sessionId === host.__DSH_SESSION_ID__
      && picker && !picker.disabled && picker.getBoundingClientRect().height > 0
      && picker.textContent.includes(label) && editor && editor.getAttribute('aria-disabled') !== 'true'
      && editor.getBoundingClientRect().height > 0;
  }, { folderId, label: folderId ? identity.folderName : 'No folder' }, { timeout: 60000 });
  frame = await ready();
}
async function folderSidebarNewChatFlow() {
  assert(identity.folderId, 'Fixture folderId required for folder sidebar acceptance');
  const row = page.locator(`#folder-${identity.folderId}-button`);
  if (!await row.isVisible()) await page.getByText(/^(Folders|对话组|文件夹)$/).filter({ visible: true }).first().click();
  await row.waitFor({ state: 'visible' });
  const ordinaryNew = page.getByRole('button', { name: /^(New Chat|新建聊天|新对话)$/ }).filter({ visible: true }).first();
  await ordinaryNew.click();
  await page.waitForURL('**/');
  frame = await ready();
  await frame.waitForFunction(() => !window.__WANGH_WORKSPACE__?.folderId);
  await shot('ordinary-new-no-folder');
  await row.hover();
  await row.getByRole('button', { name: /^(Folder Menu|文件夹菜单)$/ }).click();
  await page.getByRole('menuitem', { name: /^(New Chat|新建聊天|新对话)$/ }).click();
  await page.waitForURL('**/');
  frame = await ready();
  await readyFolder(identity.folderId);
  assert.equal(await frame.locator('[data-chat-flow-kind="user"]').count(), 0, 'Folder New Chat is not blank');
  await shot('folder-new-bound');
  return { ordinaryNewChatFolderId: null, folderNewChatFolderId: identity.folderId };
}
const smallFiles = () => [
  { name: 'acceptance-notes.txt', mimeType: 'text/plain', buffer: Buffer.from('Acceptance file preview.\nSmall original text file.\n') },
  { name: 'acceptance-notes.md', mimeType: 'text/markdown', buffer: Buffer.from('# Acceptance file preview\n\nA **small** markdown file with $E=mc^2$.\n') },
  { name: 'acceptance-page.html', mimeType: 'text/html', buffer: Buffer.from('<!doctype html><html><body><h1>Acceptance file preview</h1><p>Small HTML file.</p></body></html>') },
];
async function pendingFilePreviews() {
  const files = smallFiles();
  await frame.locator('[data-composer-card] input[type="file"]:not([webkitdirectory])').setInputFiles(files);
  await frame.waitForFunction(() => !document.querySelector('[data-composer-card] [role="progressbar"]'), null, { timeout: 60000 });
  for (const file of files) {
    const card = frame.locator(`[data-composer-card] div[title="${file.name}"]`);
    const open = card.getByRole('button', { name: /^(Pending files|待发送文件)$/ });
    await open.click();
    const dialog = page.getByRole('dialog').filter({ has: page.getByRole('button', { name: /^(Close file preview|关闭文件预览)$/ }) });
    await dialog.waitFor();
    assert.equal(await dialog.getByRole('alert').count(), 0, 'Original attachment preview reported an error');
    const metadata = await dialog.locator('.file-metadata').evaluate(element => [...element.children].map(child => ({
      text: child.textContent.trim(), separator: getComputedStyle(child, '::before').content,
    })));
    assert(metadata.every(item => item.text.length > 0), 'File preview metadata contains an empty item');
    assert(!metadata[0] || ['none', 'normal', '""'].includes(metadata[0].separator), 'First metadata item has a leading separator');
    assert(metadata.slice(1).every(item => item.separator.includes('·')), 'Metadata separator is missing between actual fields');
    (report.measurements.previewMetadata ??= []).push({ file: file.name, fields: metadata });
    if (file.name.endsWith('.txt')) await dialog.getByText('Acceptance file preview.', { exact: false }).first().waitFor();
    else {
      await dialog.getByRole('button', { name: /^(Source(?: code)?|源代码|源码)$/ }).click();
      await dialog.locator('pre').first().waitFor();
      assert((await dialog.locator('pre').first().innerText()).includes('Acceptance file preview'));
      await shot(`attachment-${file.name}-source`);
      await dialog.getByRole('button', { name: /^(Preview|预览)$/ }).click();
      if (file.name.endsWith('.html')) await dialog.frameLocator('iframe').getByRole('heading', { name: 'Acceptance file preview' }).waitFor();
      else await dialog.getByRole('heading', { name: 'Acceptance file preview' }).waitFor();
    }
    await shot(`attachment-${file.name}-preview`);
    await dialog.getByRole('button', { name: /^(Close file preview|关闭文件预览)$/ }).click();
    await dialog.waitFor({ state: 'hidden' });
    await card.getByRole('button', { name: new RegExp(`^(Remove file|移除文件) ${file.name.replaceAll('.', '\\.')}$`) }).click();
  }
}
async function searchHistory() {
  await page.getByRole('button', { name: /^(Search|搜索)$/ }).filter({ visible: true }).first().click();
  const search = page.locator('#search-input');
  await search.fill('host-acceptance-marker');
  const modal = page.getByRole('dialog').filter({ has: search });
  const result = modal.locator(`a[href="/c/${firstChatId}"]`);
  await result.waitFor({ state: 'visible', timeout: 60000 });
  assert.equal(await modal.getByText(/Failed to search conversations|无法搜索对话/).count(), 0);
  await shot('history-search');
  await result.click();
  await modal.waitFor({ state: 'hidden' });
  frame = await ready(firstChatId);
  await frame.getByText(identity.replyMarker, { exact: false }).first().waitFor();
}
async function workspaceFiles({ defaultWorkspace = false, terminalThemes = false } = {}) {
  if (!defaultWorkspace) {
    assert(identity.folderId, 'Fixture folderId required for folder workspace acceptance');
    const folder = page.locator(`#folder-${identity.folderId}-button`);
    if (!await folder.isVisible()) await page.getByText(/^(Folders|对话组|文件夹)$/).filter({ visible: true }).first().click();
    await folder.click();
    await page.waitForURL(url => url.pathname === '/');
    frame = await ready();
    await frame.waitForFunction(folderId => window.__WANGH_WORKSPACE__?.folderId === folderId, identity.folderId);
  } else {
    await frame.waitForFunction(() => window.__WANGH_WORKSPACE__?.folderId == null && window.__WANGH_WORKSPACE__?.projectId == null);
  }
  await page.getByRole('button', { name: /^(Toggle Sidebar|切换侧边栏)$/ }).filter({ visible: true }).last().click();
  const filesTab = frame.getByRole('tab', { name: /^(Files|文件)(?:\s|$)/ }).filter({ visible: true }).first();
  const panel = frame.locator('[data-sidebar-right-panel][data-sidebar-right-open]:visible');
  await panel.waitFor();
  if (!await filesTab.isVisible()) await panel.locator('[data-sidebar-right-guide-entry="files"]').click();
  await filesTab.click();
  const tree = frame.locator('[data-files-state="tree"]');
  await tree.waitFor({ state: 'visible', timeout: 60000 });
  await tree.locator('[data-files-row="loading"]').waitFor({ state: 'hidden', timeout: 60000 });
  assert.equal(await tree.locator('[data-files-row="failed"]').count(), 0, 'Workspace listing failed');
  const files = smallFiles();
  await tree.getByRole('button', { name: /^(File actions|文件操作)$/ }).click();
  const upload = frame.getByRole('menuitem', { name: /^(Upload files|上传文件)$/ });
  await upload.waitFor();
  await upload.evaluate(element => { if (element.disabled || element.getAttribute('aria-disabled') === 'true') throw new Error('Bound workspace upload is disabled'); });
  const chooser = page.waitForEvent('filechooser');
  await upload.click();
  await (await chooser).setFiles(files);
  for (const file of files) {
    await tree.locator(`[data-files-entry="file"][data-files-path$="/${file.name}"]`).waitFor({ state: 'visible', timeout: 60000 });
  }
  if (defaultWorkspace) {
    const editor = editorFor(frame);
    const referenceRow = tree.locator(`[data-files-entry="file"][data-files-path$="/${files[0].name}"]`);
    await referenceRow.hover();
    await referenceRow.getByRole('button', { name: new RegExp(`^(Reference in conversation|引用到对话): ${files[0].name.replaceAll('.', '\\.')}$`) }).click();
    assert((await editor.innerText()).includes(files[0].name), 'Files hover @ action did not insert the uploaded file reference');
    report.measurements.defaultWorkspaceReference = { folderId: null, projectId: null, uploadedFile: files[0].name, hoverAction: true, inserted: true };
    await shot('default-workspace-file-reference');
    await clearFixtureDraft();
  }
  await shot('workspace-list');
  const text = files[0];
  const textRow = tree.locator(`[data-files-entry="file"][data-files-path$="/${text.name}"]`);
  await textRow.getByRole('button', { name: text.name, exact: true }).click();
  const preview = frame.locator('[data-document-preview]').filter({ visible: true });
  await preview.getByText('Acceptance file preview.', { exact: false }).first().waitFor({ state: 'visible', timeout: 60000 });
  await shot('workspace-text-preview');
  // Refocus the existing native file-tree tab after document preview.
  await filesTab.click();
  await tree.waitFor({ state: 'visible' });
  await textRow.getByRole('button', { name: new RegExp(`^(File actions|文件操作): ${text.name.replaceAll('.', '\\.')}$`) }).click();
  const download = page.waitForEvent('download');
  await frame.getByRole('menuitem', { name: /^(Download|下载)$/ }).click();
  const saved = await download;
  const target = path.join(output, `download-${text.name}`);
  await saved.saveAs(target);
  assert.deepEqual(fs.readFileSync(target), text.buffer, 'Downloaded workspace file differs from uploaded bytes');
  const markdown = files[1];
  await tree.locator(`[data-files-entry="file"][data-files-path$="/${markdown.name}"]`).getByRole('button', { name: markdown.name, exact: true }).click();
  await frame.locator('[data-document-markdown]').getByRole('heading', { name: 'Acceptance file preview' }).waitFor({ state: 'visible', timeout: 60000 });
  await shot('workspace-markdown-preview');
  await frame.locator('[data-document-viewer-menu]:visible').click();
  await frame.getByRole('menuitem', { name: /^(Plain text|Text|纯文本)$/ }).click();
  await frame.locator('[data-document-preview]:visible').getByText('# Acceptance file preview', { exact: false }).first().waitFor();
  await shot('workspace-markdown-source');
  await frame.getByRole('button', { name: /^(New terminal|新建终端|新终端)$/ }).filter({ visible: true }).click();
  const terminal = frame.locator('[data-interactive-terminal]:visible');
  await terminal.waitFor({ timeout: 60000 });
  await frame.locator('[data-interactive-terminal][data-phase="ready"]:visible').waitFor({ timeout: 60000 });
  const terminalTab = frame.getByRole('tab', { name: /Terminal|终端/ }).filter({ visible: true }).first();
  await terminalTab.waitFor();
  if (terminalThemes) {
    const markers = ['fixture-plain-text', 'fixture-ansi-red', 'fixture-ansi-blue'];
    const rows = terminal.locator('.xterm-rows > div');
    await terminal.locator('.xterm').click();
    await page.keyboard.insertText("printf '\\033[0mfixture-%s\\n\\033[91mfixture-%s\\033[0m\\n\\033[94mfixture-%s\\033[0m\\n' plain-text ansi-red ansi-blue");
    await page.keyboard.press('Enter');
    for (const marker of markers) await rows.filter({ hasText: marker }).waitFor();
    const colors = [];
    for (const [theme, label, dark] of [['light', /^(Light|浅色)$/, false], ['dark', /^(Dark|暗色)$/, true]]) {
      await changeTheme(label, dark);
      await terminal.locator('.xterm').waitFor({ state: 'visible' });
      await frame.evaluate(() => new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve))));
      colors.push(await terminal.evaluate((element, { theme, markers }) => {
        const background = getComputedStyle(element.querySelector('.xterm-scrollable-element')).backgroundColor;
        const underlay = getComputedStyle(element.querySelector('.xterm-viewport')).backgroundColor;
        const probe = document.createElement('span');
        probe.style.backgroundColor = 'var(--dsw-alias-bg-layer-1)';
        probe.style.color = 'var(--dsw-alias-label-primary)';
        element.append(probe);
        const expectedBackground = getComputedStyle(probe).backgroundColor;
        const expectedText = getComputedStyle(probe).color;
        probe.remove();
        const rows = Array.from(element.querySelectorAll('.xterm-rows > div'));
        const [textColor, ansiRed, ansiBlue] = markers.map(marker => {
          const row = rows.find(row => row.textContent.trim() === marker);
          return getComputedStyle(row.querySelector('span')).color;
        });
        return { theme, background, underlay, expectedBackground, textColor, expectedText, ansiRed, ansiBlue };
      }, { theme, markers }));
      await shot(`terminal-${theme}`);
    }
    report.measurements.terminalThemes = colors;
    for (const color of colors) {
      assert.equal(color.background, color.expectedBackground, `${color.theme} terminal background`);
      assert.equal(color.underlay, color.expectedBackground, `${color.theme} terminal underlay`);
      assert.equal(color.textColor, color.expectedText, `${color.theme} terminal plain text`);
      assert.equal(new Set([color.textColor, color.ansiRed, color.ansiBlue]).size, 3, `${color.theme} terminal ANSI colors`);
    }
    assert.notEqual(colors[0].background, colors[1].background, 'Terminal background did not switch theme');
    assert.notEqual(colors[0].textColor, colors[1].textColor, 'Terminal plain text did not switch theme');
    assert.equal(colors[0].ansiRed, colors[1].ansiRed, 'Terminal ANSI red changed with the theme');
    assert.equal(colors[0].ansiBlue, colors[1].ansiBlue, 'Terminal ANSI blue changed with the theme');
    await changeTheme(/^(Light|浅色)$/, false);
  }
  const beforePanel = await panel.boundingBox();
  const handle = frame.locator('[data-side="rightbar"]');
  const resizeEvidence = report.measurements.sidebarResize = { beforePanel, dragTargets: [] };
  const drag = async destination => {
    const box = await handle.boundingBox();
    assert(box, 'Open sidebar has no resize handle');
    const x = box.x + box.width / 2;
    const y = box.y + Math.min(100, box.height / 2);
    const hit = await page.evaluate(({ x, y }) => {
      const element = document.elementFromPoint(x, y);
      return { tag: element?.tagName, id: element?.id };
    }, { x, y });
    resizeEvidence.dragTargets.push({ box, x, y, destination, hit });
    assert.equal(hit.tag, 'IFRAME', 'Native right sidebar resize handle is covered by the host');
    await page.mouse.move(x, y);
    await page.mouse.down();
    await page.mouse.move(destination, y, { steps: 12 });
    await page.mouse.up();
  };
  const frameBox = await activeFrame().boundingBox();
  await drag(frameBox.x + 5);
  const expandedPanel = await panel.boundingBox();
  resizeEvidence.expandedPanel = expandedPanel;
  assert(expandedPanel.width > beforePanel.width, 'Dragging sidebar to the edge did not expand it');
  await drag(frameBox.x + frameBox.width - beforePanel.width);
  await frame.waitForFunction(expected => {
    const panel = document.querySelector('[data-sidebar-right-panel][data-sidebar-right-open]');
    return panel && Math.abs(panel.getBoundingClientRect().width - expected) <= 3;
  }, beforePanel.width);
  await frame.locator('[data-sidebar-right-mode="fullscreen"]:visible').click();
  await frame.locator('[data-sidebar-right-panel="fullscreen"][data-sidebar-right-open]').waitFor();
  await frame.locator('[data-sidebar-right-mode="push"]:visible').click();
  await handle.waitFor();
  assert.equal(await terminal.isVisible(), true, 'Resizing lost the terminal tab');
  Object.assign(resizeEvidence, { restoredPanel: await panel.boundingBox(), terminalVisible: true });
  await shot('terminal-sidebar-restored');
  await page.getByRole('button', { name: /^(Toggle Sidebar|切换侧边栏)$/ }).filter({ visible: true }).last().click();
  await frame.locator('[data-sidebar-right-panel][data-sidebar-right-open]').waitFor({ state: 'hidden' });
}

async function emojiStreamStability() {
  await clearFixtureDraft();
  await editorFor(frame).fill('host-acceptance-emoji-regression: respond with the deterministic long emoji fixture');
  await sendPrompt();
  await waitReply('Host acceptance emoji regression complete.');
  const reply = frame.locator('[data-assistant-text]').last();
  assert((await reply.innerText()).includes('😀'), 'The long emoji mock reply did not render');
  await shot('emoji-reply-completed');
  const start = performance.now();
  const requestOffset = report.requests.length;
  const socketOffset = report.socketEvents?.length ?? 0;
  const warningOffset = report.connectionWarnings?.length ?? 0;
  const pageErrorOffset = report.pageErrors.length;
  const documentHandle = await frame.evaluateHandle(() => document);
  const samples = [];
  while (performance.now() - start < 30000) {
    samples.push(await page.evaluate(() => {
      const element = document.querySelector('iframe[data-dsh-conversation]');
      return { hostBusy: element?.closest('[data-dsh-surface]')?.getAttribute('aria-busy'),
        inert: Boolean(element?.closest('[inert]')), editable: element?.contentDocument?.querySelector('[data-composer-input]')?.getAttribute('contenteditable'),
        error: Boolean(document.querySelector('.surface-error')) };
    }));
    await new Promise(resolve => setTimeout(resolve, 1000));
  }
  const catalogue = {};
  const catalogueTimes = {};
  for (const request of report.requests.slice(requestOffset)) {
    if (/\/api\/(?:session[/.](?:list|modelCatalog|permissions|presets)|permissionPresets[/.]catalog|agentPresets[/.]list)$/.test(request.path)) {
      catalogue[request.path] = (catalogue[request.path] ?? 0) + 1;
      (catalogueTimes[request.path] ??= []).push(request.startMs);
    }
  }
  const sockets = (report.socketEvents ?? []).slice(socketOffset);
  const warnings = (report.connectionWarnings ?? []).slice(warningOffset);
  const elapsedMs = performance.now() - start;
  const sameDocument = await frame.evaluate(retained => retained === document, documentHandle);
  await documentHandle.dispose();
  report.measurements.emojiStreamStability = { elapsedMs, catalogue, catalogueTimes, sockets, warnings, sameDocument, samples,
    socketCloseReasonLimit: 'Playwright reports close events but no close code or reason' };
  assert(elapsedMs >= 30000);
  assert(samples.every(sample => sample.hostBusy === 'false' && !sample.inert && sample.editable === 'true' && !sample.error), 'Conversation became unavailable after the emoji reply');
  // End-of-run cleanup unsets the parent and optional Flash providers. Their
  // adapter events may yield two adjacent catalogue reads without reconnecting.
  assert(Object.entries(catalogueTimes).every(([path, times]) => times.length <= 1
    || path.endsWith('/modelCatalog') && times.length <= 2 && times.at(-1) - times[0] <= 1000),
  'Session/model catalogue repeatedly reloaded outside one provider-cleanup burst');
  assert.equal(sockets.length, 0, 'A WebSocket closed or failed after the reply');
  assert.equal(warnings.length, 0, 'Connection warning occurred after the reply');
  assert.equal(report.pageErrors.length, pageErrorOffset, 'Page exception occurred after the reply');
  assert(sameDocument, 'The resident iframe document was replaced during the stable window');
  await shot('emoji-reply-stable-30s');
}

async function codeSourcePreview() {
      const table = frame.locator('[data-chat-flow] table').last();
      await table.waitFor();
      report.measurements.tableScroll = await table.evaluate(element => {
        const scroll = element.parentElement;
        scroll.scrollLeft = scroll.scrollWidth;
        return { overflow: getComputedStyle(scroll).overflowX, clientWidth: scroll.clientWidth,
          scrollWidth: scroll.scrollWidth, scrollLeft: scroll.scrollLeft,
          documentOverflow: document.documentElement.scrollWidth - document.documentElement.clientWidth };
      });
      const tableScroll = report.measurements.tableScroll;
      assert.equal(tableScroll.overflow, 'auto');
      assert(tableScroll.scrollWidth > tableScroll.clientWidth && tableScroll.scrollLeft > 0, 'Wide table has no independent horizontal scroll');
      assert(tableScroll.documentOverflow <= 1, 'Wide table expanded the conversation document');
      const block = frame.locator('.md-code-block[data-code-language="latex"]').last();
      await block.scrollIntoViewIfNeeded();
      await block.getByRole('button', { name: /^(Preview|预览)$/ }).click();
      await block.getByRole('button', { name: /^(Source|源码)$/ }).waitFor();
      await block.locator('[data-code-block-content] .katex').first().waitFor();
      assert.equal(await block.locator('[data-code-block-content] pre').count(), 0, 'Source and preview render simultaneously');
      await shot('code-preview');
      await block.getByRole('button', { name: /^(Source|源码)$/ }).click();
      await block.locator('[data-code-block-content] pre').waitFor();
      assert.equal(await block.locator('[data-code-block-content] .katex').count(), 0, 'Preview remains after returning to source');
      await shot('code-source');
}


async function assembledCurrent() {
  const cases = identity.assembledCases;
  assert(cases?.nativeChats?.length >= 2 && cases.legacyChat && cases.sharedFile,
    'assembled-current requires private seeded nativeChats, legacyChat and sharedFile cases');
  const [source, other] = cases.nativeChats;
  const shared = cases.sharedFile;
  const reusedIdle = args['assembled-reuse-idle-report'];
  if (reusedIdle) {
    const evidence = JSON.parse(fs.readFileSync(reusedIdle, 'utf8'));
    assert.equal(evidence.status, 'passed');
    assert.equal(evidence.partial?.independentStep, 'assembled-idle-retirement-resume');
    assert.equal(evidence.measurements?.idleRetirement?.explicitPrompts, 1);
    assert.equal(evidence.measurements?.idleRetirement?.resumedObserved, true);
    report.partial = { fullSuite: false, remainingSteps: 3, reusedIdleEvidence: path.resolve(reusedIdle) };
  }
  assert(source.sessionId && other.sessionId && shared.absolutePath && shared.text && shared.heading,
    'Seeded native bindings and original Markdown file metadata are required');
  await page.goto(`${origin}/c/${source.id}`, { waitUntil: 'domcontentloaded' });
  await dismissWelcome();
  frame = await ready(source.id);
  await frame.getByText(source.marker, { exact: false }).first().waitFor();
  let availabilityReads = 0;
  const availability = async () => {
    const response = await page.request.post(`${origin}/api/v1/wanglab/dsh/chats/${source.id}/api/session/list`, {
      headers: { Authorization: `Bearer ${identity.token}` },
      data: { type: 'client-request', rpcId: `fixture-availability-${++availabilityReads}`, method: 'session/list',
        payload: { args: { request: { sessionIds: [source.sessionId] } } } },
    });
    assert.equal(response.status(), 200, 'Could not observe fixture native agent availability');
    const envelope = await response.json();
    assert.equal(envelope.result?.ok, true, 'Native availability read failed');
    const item = envelope.result.value.items.find(item => item.sessionId === source.sessionId);
    assert(item, 'Durable source session disappeared during availability observation');
    return item.agentAvailable;
  };
  const pending = smallFiles()[0];
  if (cases.idleTimeoutSeconds) {
    assert.equal(await availability(), true, 'Source never became a live agent; this would not test retirement');
    await editorFor(frame).fill('assembled-unsent-draft-retained');
    await frame.locator('[data-composer-card] input[type="file"]:not([webkitdirectory])').setInputFiles([pending]);
    await frame.waitForFunction(() => !document.querySelector('[data-composer-card] [role="progressbar"]'));
    assert.equal(await frame.locator(`[data-composer-card] div[title="${pending.name}"]`).count(), 1);
  }

  const checkIdleRetirement = async () => {
  assert(await step('assembled-idle-retirement-resume', async () => {
    const model = frame.getByRole('button', { name: /^(Select model, current|选择模型)/ }).first();
    const modelBefore = (await model.innerText()).trim();
    const draftBefore = await editorFor(frame).innerText();
    const usersBefore = await frame.locator('[data-chat-flow-kind="user"]').count();
    const deadline = performance.now() + (cases.idleTimeoutSeconds + 30) * 1000;
    const samples = [];
    while (await availability()) {
      samples.push({ atMs: performance.now(), available: true });
      assert(performance.now() < deadline, 'Actual fixture reaper did not retire the idle agent');
      await new Promise(resolve => setTimeout(resolve, 1000));
    }
    samples.push({ atMs: performance.now(), available: false });
    assert.equal(await editorFor(frame).isEditable(), true, 'Idle retirement disabled the resident input');
    assert.equal(await editorFor(frame).innerText(), draftBefore, 'Idle retirement dropped the draft');
    assert.equal((await model.innerText()).trim(), modelBefore, 'Idle retirement dropped the current model');
    assert.equal(await frame.locator(`[data-composer-card] div[title="${pending.name}"]`).count(), 1, 'Idle retirement dropped or duplicated the pending attachment');
    await frame.getByText(source.marker, { exact: false }).first().waitFor();
    assert.equal(await frame.evaluate(() => window.__DSH_SESSION_ID__), source.sessionId);
    assert(await page.evaluate(() => {
      const iframe = document.querySelector('iframe[data-dsh-conversation]');
      return iframe === window.__acceptanceFrame && iframe.contentDocument === window.__acceptanceDocument
        && iframe.contentWindow === window.__acceptanceWindow && iframe.getAttribute('src') === window.__acceptanceSrc;
    }), 'Idle retirement replaced the resident iframe');
    await shot('assembled-idle-retained');
    const promptOffset = report.requests.length;
    await sendPrompt(); await waitReply(identity.replyMarker);
    const prompts = report.requests.slice(promptOffset).filter(request => request.method === 'POST' && /\/api\/session[/.]prompt$/.test(request.path));
    assert.equal(prompts.length, 1, 'Idle resume duplicated the explicit prompt');
    assert.equal(await frame.locator('[data-chat-flow-kind="user"]').count(), usersBefore + 1, 'Idle resume duplicated the user turn');
    assert.equal(await frame.evaluate(() => window.__DSH_SESSION_ID__), source.sessionId, 'Idle resume created a new native session');
    assert.equal(await availability(), true, 'Explicit prompt did not restore the live agent');
    assert.equal((await model.innerText()).trim(), modelBefore, 'Idle resume changed the selected model');
    assert(await page.evaluate(() => {
      const iframe = document.querySelector('iframe[data-dsh-conversation]');
      return iframe === window.__acceptanceFrame && iframe.contentDocument === window.__acceptanceDocument
        && iframe.contentWindow === window.__acceptanceWindow && iframe.getAttribute('src') === window.__acceptanceSrc;
    }), 'Idle resume replaced the resident iframe');
    await frame.getByText(source.marker, { exact: false }).first().waitFor();
    report.measurements.idleRetirement = { timeoutSeconds: cases.idleTimeoutSeconds, samples,
      liveObserved: true, retiredObserved: true, resumedObserved: true, sessionRetained: true, draftRetained: true,
      modelRetained: true, attachmentCount: 1, historyRetained: true, explicitPrompts: 1, newUserTurns: 1 };
    await shot('assembled-idle-resumed');
  }), 'Idle retirement/resume acceptance failed');
  };

  if (args['assembled-idle-only'] === 'true') {
    report.partial = { independentStep: 'assembled-idle-retirement-resume', fullSuite: false };
    await page.evaluate(() => {
      const iframe = document.querySelector('iframe[data-dsh-conversation]');
      window.__acceptanceFrame = iframe; window.__acceptanceDocument = iframe.contentDocument;
      window.__acceptanceWindow = iframe.contentWindow; window.__acceptanceSrc = iframe.getAttribute('src');
    });
    await checkIdleRetirement();
    assert.equal(report.requests.filter(request => request.method === 'POST' && /\/api\/session[/.]prompt$/.test(request.path)).length, 1);
    return;
  }

  assert(await step('assembled-native-and-legacy-search-preview', async () => {
    await page.getByRole('button', { name: /^(Search|搜索)$/ }).filter({ visible: true }).first().click();
    const search = page.locator('#search-input');
    await search.fill(cases.searchQuery);
    const modal = page.getByRole('dialog').filter({ has: search });
    const preview = modal.locator('#chat-preview');
    const result = item => modal.locator(`a[href="/c/${item.id}"]`).first();
    for (const item of [source, other, cases.legacyChat]) await result(item).waitFor({ state: 'visible', timeout: 60000 });
    const checkNative = async (item, stale) => {
      await preview.locator(`a[href="/c/${item.id}"]`).waitFor();
      assert.equal((await preview.locator(`a[href="/c/${item.id}"]`).innerText()).trim(), item.title);
      const element = preview.locator('iframe[title="Read-only"]');
      await element.waitFor({ state: 'visible', timeout: 60000 });
      await page.waitForFunction(({ id, sessionId }) => {
        const iframe = document.querySelector('#chat-preview iframe');
        return iframe && !iframe.classList.contains('invisible')
          && iframe.contentWindow?.__DSH_SESSION_ID__ === sessionId
          && !document.querySelector('#chat-preview [role="alert"]')
          && document.querySelector(`#chat-preview a[href="/c/${id}"]`);
      }, { id: item.id, sessionId: item.sessionId }, { timeout: 60000 });
      const target = await (await element.elementHandle()).contentFrame();
      assert(target, 'Native search inspection iframe missing');
      await target.getByText(item.marker, { exact: false }).first().waitFor({ state: 'visible', timeout: 60000 });
      assert.equal(await target.evaluate(() => window.__DSH_READ_ONLY__), true, 'Native inspection is writable');
      assert.equal(await editorFor(target).count(), 0, 'Read-only preview exposed an editable composer');
      assert.equal(await target.getByText(stale.marker, { exact: false }).count(), 0, 'Previous native history leaked into selected preview');
      assert.equal(await preview.getByRole('alert').count(), 0, 'Native preview reported a failure');
    };
    const offset = report.websocket?.length ?? 0;
    await result(source).hover(); await checkNative(source, other);
    await shot('assembled-search-native');
    await result(other).hover(); await checkNative(other, source);
    for (const item of [source, other, source, other]) await result(item).focus();
    await checkNative(other, source);
    const streams = (report.websocket ?? []).slice(offset);
    for (const item of [source, other]) {
      const own = streams.filter(event => event.path.includes(`/chats/${item.id}/preview/dsh/`));
      assert(own.some(event => event.direction === 'sent' && event.method === 'session/follow'
        && event.argumentNames?.includes('request') && event.nativeSession === anonymous(item.sessionId)),
      'Native preview did not subscribe through current named Remote protocol');
      assert(own.some(event => event.direction === 'received' && event.snapshot), 'Native preview never received a real history snapshot');
    }
    report.measurements.searchNative = { nativeTargets: 2, rapidSelections: 4, staleTitleOrHistory: false,
      namedRemoteFollow: true, snapshotsRead: true,
      documents: report.requests.filter(request => /\/preview\/dsh\/?$/.test(request.path))
        .map(request => ({ status: request.status, contentEncoding: request.contentEncoding })) };
    const legacyOffset = report.requests.length;
    await result(cases.legacyChat).hover();
    await preview.locator(`a[href="/c/${cases.legacyChat.id}"]`).waitFor();
    await preview.getByText(cases.legacyChat.marker, { exact: false }).first().waitFor({ state: 'visible', timeout: 60000 });
    assert.equal(await preview.locator('iframe').count(), 0, 'Legacy preview created a native session surface');
    assert.equal(await editorFor(preview).count(), 0, 'Legacy preview exposed an editable composer');
    assert.equal(await preview.getByRole('alert').count(), 0, 'Legacy preview reported a failure');
    assert.equal(report.requests.slice(legacyOffset).filter(request => request.path.includes(`/chats/${cases.legacyChat.id}/preview/dsh/`)).length, 0);
    await shot('assembled-search-legacy');
    await search.press('Escape');
    await modal.waitFor({ state: 'hidden' });
    frame = await ready(source.id);
  }), 'Search preview acceptance failed');

  const files = async () => {
    let tab = frame.getByRole('tab', { name: /^(Files|文件)(?:\s|$)/ }).filter({ visible: true }).first();
    if (!await tab.isVisible()) {
      await page.getByRole('button', { name: /^(Toggle Sidebar|切换侧边栏)$/ }).filter({ visible: true }).last().click();
      tab = frame.getByRole('tab', { name: /^(Files|文件)(?:\s|$)/ }).filter({ visible: true }).first();
    }
    await tab.click();
    const tree = frame.locator('[data-files-state="tree"]').filter({ visible: true });
    await tree.waitFor({ state: 'visible', timeout: 60000 });
    const directory = tree.locator('[data-files-entry="directory"][data-files-path*="/.folder-files/"]')
      .filter({ has: frame.getByRole('button', { name: source.title, exact: true }) }).first();
    await directory.waitFor({ state: 'visible', timeout: 60000 });
    const button = directory.getByRole('button', { name: source.title, exact: true }).first();
    if (await button.getAttribute('aria-expanded') !== 'true') await button.click();
    const row = tree.locator(`[data-files-entry="file"][data-files-path*="/.folder-files/"][data-files-path$="/${shared.name}"]`).first();
    await row.waitFor({ state: 'visible', timeout: 60000 });
    for (const name of shared.extraNames ?? []) {
      await directory.locator(`[data-files-entry="file"][data-files-path$="/${name}"]`).waitFor({ state: 'visible', timeout: 60000 });
    }
    assert.equal(await tree.locator('[data-files-row="failed"]').count(), 0, 'Canonical Files listing failed');
    return { tab, tree, row, path: await row.getAttribute('data-files-path') };
  };
  const referenceAndPreview = async view => {
    await view.row.hover();
    await view.row.getByRole('button', { name: /^(Reference in conversation|引用到对话): / }).click();
    const editor = editorFor(frame);
    assert((await editor.innerText()).includes(shared.name), 'Original shared file reference was not inserted');
    await editor.press('ControlOrMeta+a');
    const copied = await editor.evaluate(element => {
      const data = new DataTransfer();
      element.dispatchEvent(new ClipboardEvent('copy', { clipboardData: data, bubbles: true, cancelable: true }));
      return data.getData('text/plain');
    });
    const cwd = await frame.evaluate(() => window.__WANGH_WORKSPACE__?.root);
    const expected = shared.absolutePath.startsWith(`${cwd}/`) ? shared.absolutePath.slice(cwd.length + 1) : shared.absolutePath;
    assert(copied.includes(expected), 'Shared @ reference uses virtual display path instead of original file path');
    await editor.press('ArrowRight');
    await view.row.getByRole('button', { name: shared.name, exact: true }).click();
    await frame.locator('[data-document-markdown]').getByRole('heading', { name: shared.heading, exact: true }).waitFor({ state: 'visible', timeout: 60000 });
    await frame.getByText(shared.marker, { exact: false }).first().waitFor();
    const header = frame.locator('[data-document-preview]:visible [data-textpreview-path]');
    assert.equal((await header.innerText()).trim(), shared.name, 'Shared file preview exposed a virtual namespace in its header');
    const titles = await header.evaluate(element => [element, ...element.querySelectorAll('[title]')]
      .map(element => element.getAttribute('title') ?? '').join(' '));
    assert(!titles.includes('.folder-files') && !titles.includes(source.id), 'Shared file header tooltip exposed an internal source address');
    const fileTabs = frame.getByRole('tab', { name: /^(Files|文件)(?:\s|$)/ }).filter({ visible: true });
    const count = await fileTabs.count();
    await frame.getByRole('button', { name: /^(Open folder|打开文件夹)$/ }).filter({ visible: true }).first().click();
    await view.tree.waitFor({ state: 'visible' });
    assert.equal(await fileTabs.count(), count, 'Folder plus duplicated an existing Files tab');
    assert.equal(await view.tab.getAttribute('aria-selected'), 'true', 'Folder plus did not return from file preview to Files');
    await view.row.getByRole('button', { name: shared.name, exact: true }).click();
    await frame.locator('[data-document-markdown]').getByRole('heading', { name: shared.heading, exact: true }).waitFor();
  };
  assert(await step('assembled-shared-folder-original-file-resident-move', async () => {
    await editorFor(frame).fill('assembled-unsent-draft-retained');
    const before = await frame.evaluate(() => ({ sessionId: window.__DSH_SESSION_ID__, root: window.__WANGH_WORKSPACE__?.root }));
    await page.evaluate(() => {
      const iframe = document.querySelector('iframe[data-dsh-conversation]');
      window.__acceptanceFrame = iframe; window.__acceptanceDocument = iframe.contentDocument;
      window.__acceptanceWindow = iframe.contentWindow; window.__acceptanceSrc = iframe.getAttribute('src');
    });
    const item = page.locator(`[data-chat-id="${source.id}"]`).filter({ visible: true }).first();
    await item.hover(); await item.getByRole('button', { name: 'Chat Menu', exact: true }).first().click();
    await page.getByRole('menuitem', { name: /^(Move|移动)$/ }).hover();
    const moved = page.waitForResponse(response => new URL(response.url()).pathname === `/api/v1/chats/${source.id}/folder`
      && response.request().method() === 'POST');
    await page.getByRole('menuitem', { name: identity.folderName, exact: true }).click();
    assert.equal((await moved).status(), 200, 'Current chat move failed');
    await frame.waitForFunction(folderId => window.__WANGH_WORKSPACE__?.folderId === folderId, identity.folderId);
    assert.deepEqual(await frame.evaluate(() => ({ sessionId: window.__DSH_SESSION_ID__, root: window.__WANGH_WORKSPACE__?.root })), before,
      'Folder move changed native session or working directory');
    assert(await page.evaluate(() => {
      const iframe = document.querySelector('iframe[data-dsh-conversation]');
      return iframe === window.__acceptanceFrame && iframe.contentDocument === window.__acceptanceDocument
        && iframe.contentWindow === window.__acceptanceWindow && iframe.getAttribute('src') === window.__acceptanceSrc;
    }), 'Moving the current chat replaced the resident iframe');
    assert.equal((await editorFor(frame).innerText()).trim(), 'assembled-unsent-draft-retained');
    await frame.getByText(source.marker, { exact: false }).first().waitFor();
    const oldView = await files();
    if (cases.idleTimeoutSeconds && !reusedIdle) await checkIdleRetirement();
    await referenceAndPreview(oldView);
    await shot('assembled-moved-chat-shared-file');
    await clearFixtureDraft();
    await page.locator(`#folder-${identity.folderId}-button`).click();
    await readyFolder(identity.folderId);
    const newView = await files(); await referenceAndPreview(newView);
    assert.equal(newView.path.slice(newView.path.indexOf('/.folder-files/')), oldView.path.slice(oldView.path.indexOf('/.folder-files/')),
      'Old and new folder chats list different canonical file sources');
    report.measurements.sharedFolderFile = { sameSource: true, originalReference: true, previewRead: true, plusReturnsTree: true,
      movePreservedSession: true, movePreservedCwd: true, movePreservedDraft: true, movePreservedHistory: true, iframeRetained: true };
    await shot('assembled-new-folder-shared-file');
  }), 'Shared folder Files acceptance failed');

  assert(await step('assembled-live-markdown-preview-setting', async () => {
    const rendered = frame.locator('[data-document-markdown]');
    await rendered.getByRole('heading', { name: shared.heading, exact: true }).waitFor();
    await openSettings();
    const toggle = page.locator('[role="switch"][aria-labelledby="renderMarkdownInPreviews"]');
    assert.equal(await toggle.getAttribute('aria-checked'), 'true');
    await toggle.click();
    const sourceText = frame.locator('[data-document-markdown-source] pre');
    await sourceText.waitFor({ state: 'visible' });
    const displayedSource = await sourceText.textContent();
    const terminalLfNormalized = shared.text.endsWith('\n') && displayedSource === shared.text.slice(0, -1);
    assert(displayedSource === shared.text || terminalLfNormalized, 'Markdown toggle changed source content beyond one terminal LF');
    assert.equal(await rendered.count(), 0, 'Markdown remained rendered after the live preference changed');
    await toggle.click();
    await rendered.getByRole('heading', { name: shared.heading, exact: true }).waitFor({ state: 'visible' });
    assert.equal(await sourceText.count(), 0, 'Source remained visible after re-enabling Markdown');
    await closeSettings();
    await shot('assembled-live-markdown-setting');
    report.measurements.markdownPreference = { updatedOpenPreview: true, sourceComplete: true, restoredRendered: true,
      displayNormalization: terminalLfNormalized ? 'one terminal LF omitted by text-pages line display' : 'none' };
  }), 'Live Markdown setting acceptance failed');
  assert.equal(report.requests.filter(request => request.method === 'POST' && /\/api\/session[/.]prompt$/.test(request.path)).length, cases.idleTimeoutSeconds && !reusedIdle ? 1 : 0,
    'Acceptance sent an unexpected provider prompt');
  assert(!(report.websocket ?? []).some(event => event.direction === 'sent' && /workspaceFiles\/(?:apply|write|remove|move)$/.test(event.method ?? '')),
    'Read acceptance unexpectedly invoked a native write');
  assert.deepEqual(report.pageErrors, [], 'Assembled page errors');
  assert.deepEqual(report.consoleErrors, [], 'Assembled console errors');
}

async function assembledRepair() {
  const retainFrame = () => page.evaluate(() => {
    const element = document.querySelector('iframe[data-dsh-conversation]');
    window.__acceptanceFrame = element; window.__acceptanceWindow = element.contentWindow;
    window.__acceptanceDocument = element.contentDocument; window.__acceptanceSource = element.getAttribute('src');
  });
  const retained = () => page.evaluate(() => {
    const element = document.querySelector('iframe[data-dsh-conversation]');
    return element === window.__acceptanceFrame && element.contentWindow === window.__acceptanceWindow
      && element.contentDocument === window.__acceptanceDocument && element.getAttribute('src') === window.__acceptanceSource;
  });
  const checkModel = async () => {
    const trigger = frame.getByRole('button', { name: /^(Select model, current|选择模型)/ }).first();
    await trigger.waitFor({ state: 'visible' });
    const text = (await trigger.innerText()).trim();
    assert(text && text.includes(identity.modelLabel), 'Current model trigger is empty or missing the fixture model');
    return text;
  };
  const booted = await step('assembled-cold-new', async () => {
    await page.goto(origin, { waitUntil: 'domcontentloaded' }); await dismissWelcome();
    frame = await ready();
    report.measurements.initialModel = await checkModel(); await shot('assembled-new');
  });
  assert(booted, 'Assembled cold draft failed');
  const sent = await step('assembled-mock-reply-server-clock', async () => {
    await editorFor(frame).fill(identity.prompt); await sendPrompt();
    await frame.locator('[data-chat-running]').waitFor({ state: 'visible' });
    const readDuration = () => frame.locator('[data-chat-running]').innerText();
    await frame.waitForFunction(() => /(?:Responding for|用时)\s*\d+\s*(?:s|秒)/.test(document.querySelector('[data-chat-running]')?.textContent ?? ''));
    const first = await readDuration();
    await frame.evaluate(() => { window.__acceptanceClockSkew = 30 * 86400000; });
    await frame.waitForFunction(previous => document.querySelector('[data-chat-running]')?.textContent !== previous,
      await frame.locator('[data-chat-running]').textContent(), { timeout: 10000 });
    const second = await readDuration();
    const seconds = text => { const found = text.match(/(?:Responding for|用时)\s*(\d+)\s*(s|秒)/); assert(found, `Unexpected live duration: ${text}`); return Number(found[1]); };
    assert(seconds(first) < 30 && seconds(second) >= seconds(first) && seconds(second) - seconds(first) < 10,
      'Live clock jumped with the browser wall-clock skew');
    report.measurements.liveClock = { initialSkewDays: 7, changedSkewDays: 30, first, second, monotonic: true };
    await shot('assembled-live-clock'); await waitReply(identity.replyMarker);
    await page.waitForURL('**/c/**'); firstChatId = new URL(page.url()).pathname.split('/c/')[1];
    const snapshots = (report.websocket ?? []).filter(item => item.direction === 'received' && item.snapshot);
    assert(snapshots.some(item => Number.isFinite(item.serverTime) && item.serverTime > 0), 'No opening snapshot carried optional serverTime');
    report.measurements.serverTime = { openingCount: snapshots.length, finiteSamples: snapshots.filter(item => Number.isFinite(item.serverTime)).length };
    await checkModel(); await shot('assembled-reply');
  });
  assert(sent, 'Assembled mock reply failed');
  assert(await step('assembled-history-reload-switch', async () => {
    await page.reload({ waitUntil: 'domcontentloaded' }); frame = await ready(firstChatId);
    await frame.getByText(identity.replyMarker, { exact: false }).first().waitFor(); await checkModel();
    await shot('assembled-history-reload'); await retainFrame();
    await clickNew('assembledWarmNew'); assert(await retained(), 'Warm New Chat reloaded the resident iframe src');
    await historyClick(firstChatId, 'assembledWarmHistory'); assert(await retained(), 'History switch reloaded iframe src');
    await checkModel();
  }), 'History reload/switch failed');
  assert(await step('assembled-folder-draft-rapid-carry', async () => {
    await clickNew('assembledFolderNew');
    const draft = 'Assembled rapid folder draft stays intact'; const pending = smallFiles()[0];
    await editorFor(frame).fill(draft);
    await frame.locator('[data-composer-card] input[type="file"]:not([webkitdirectory])').setInputFiles([pending]);
    await frame.waitForFunction(() => !document.querySelector('[data-composer-card] [role="progressbar"]'));
    await retainFrame();
    const picker = () => frame.getByRole('button', { name: /^(Choose workspace|选择工作区)$/ });
    const choose = async folder => {
      await picker().click();
      await frame.getByRole('menu').filter({ visible: true }).first().getByRole('menuitem', {
        name: folder ? new RegExp(identity.folderName) : /^(No folder|无文件夹)$/,
      }).click();
    };
    const samples = [];
    for (const folder of [true, false, true, false]) {
      const start = performance.now(); await choose(folder); await readyFolder(folder ? identity.folderId : null);
      assert(await retained(), 'Folder rebinding replaced the iframe/document/src');
      assert.equal(await editorFor(frame).innerText(), draft, 'Folder rebinding lost the draft');
      assert.equal(await frame.locator(`[data-composer-card] div[title="${pending.name}"]`).count(), 1, 'Folder rebinding lost or duplicated the pending file');
      samples.push({ folder: folder ? 'fixture-folder' : null, elapsedMs: performance.now() - start, model: await checkModel() });
    }
    report.measurements.folderRapidCarry = { samples, iframeRetained: true, draftRetained: true, attachmentCount: 1 };
    await shot('assembled-folder-carry');
  }), 'Folder draft rapid carry failed');
  assert.deepEqual(report.pageErrors, [], 'Assembled page errors');
}

async function pluginChunks() {
  const operation = async (name, intentionalBlank = false) => page.evaluate(({ name, intentionalBlank }) => {
    sessionStorage.setItem('acceptance-operation', name);
    Object.assign(window.__acceptanceNativeHome, { operation: name, intentionalBlank });
  }, { name, intentionalBlank });
  const recordHome = async checkpoint => {
    const trace = await page.evaluate(() => window.__acceptanceNativeHome);
    assert(trace && trace.samples > 0, 'Native-home animation-frame monitor did not run');
    (report.measurements.nativeHome ??= []).push({ checkpoint, ...trace });
  };
  assert(await step('plugins-cold-native-composer', async () => {
    const started = performance.now();
    await page.goto(origin, { waitUntil: 'domcontentloaded' });
    await dismissWelcome();
    frame = await ready();
    const model = frame.getByRole('button', { name: /^(Select model, current|选择模型)/ }).first();
    assert((await model.innerText()).includes(identity.modelLabel), 'Fixture model was not selected');
    report.measurements.coldNativeComposerMs = performance.now() - started;
    await shot('plugins-native-composer');
  }), 'Cold native composer did not become editable');
  assert(await step('plugins-mock-first-reply', async () => {
    await operation('first-send');
    await editorFor(frame).fill(identity.prompt);
    await sendPrompt();
    await waitReply(identity.replyMarker);
    await page.waitForURL('**/c/**');
    firstChatId = new URL(page.url()).pathname.split('/c/')[1];
    assert(firstChatId, 'Mock reply did not acquire a persisted host chat');
    await recordHome('first-reply');
    await shot('plugins-mock-reply');
  }), 'Mock first reply failed');
  assert(await step('plugins-lazy-trajectory-and-chat', async () => {
    await operation('trajectory');
    const chunkPath = '/client.TrajectoryView.js';
    assert.equal(report.requests.filter(request => request.path.endsWith(chunkPath)).length, 0,
      'Trajectory renderer was fetched before its tab was selected');
    const pending = page.waitForResponse(response => new URL(response.url()).pathname.endsWith(chunkPath));
    void pending.catch(() => {});
    await frame.getByRole('tab', { name: /^(Trajectory|轨迹)$/ }).click();
    const response = await pending;
    assert.equal(response.status(), 200, 'Lazy trajectory chunk transport failed');
    await frame.getByRole('toolbar', { name: /^(Trajectory toolbar|轨迹工具栏)$/ }).waitFor();
    await frame.locator('[data-trajectory-row-key]').first().waitFor();
    assert.equal(await frame.getByText(/^(Could not load trajectory|无法加载轨迹)$/).count(), 0);
    report.measurements.lazyTrajectory = { fetchedOnSelection: true, status: response.status(), renderedRows: await frame.locator('[data-trajectory-row-key]').count() };
    await shot('plugins-trajectory');
    await frame.getByRole('tab', { name: /^(Chat|对话|聊天)$/ }).click();
    await waitReply(identity.replyMarker);
    assert.equal(await editorFor(frame).isEditable(), true);
    await recordHome('trajectory-back-to-chat');
  }), 'Lazy trajectory activation failed');
  assert(await step('plugins-history-reload-and-resident-switch', async () => {
    await recordHome('before-reload');
    await operation('history-reload');
    await page.reload({ waitUntil: 'domcontentloaded' });
    frame = await ready(firstChatId);
    await waitReply(identity.replyMarker);
    await recordHome('history-reload');
    await operation('intentional-new-chat', true);
    await clickNew('pluginsWarmNew');
    await page.waitForURL(url => url.pathname === '/');
    await operation('history-switch');
    await historyClick(firstChatId, 'pluginsWarmHistory');
    await recordHome('history-reload-switch');
  }), 'History reload/switch failed');
  assert(await step('plugins-history-edit-and-resend', async () => {
    await operation('history-edit');
    const originalFrame = await activeFrame().elementHandle();
    const originalWindow = await frame.evaluateHandle(() => window);
    const users = frame.locator('[data-chat-flow-kind="user"]');
    const edit = { name: /^(Edit message|编辑消息)$/ };
    const rewind = { name: /^(Rewind to this message|回退到此消息)$/ };
    const revised = `${identity.prompt} edited`;
    await users.last().hover();
    assert.equal(await users.last().getByRole('button', rewind).count(), 0);
    await users.last().getByRole('button', edit).click();
    const editor = frame.getByRole('textbox', edit);
    await editor.fill(revised);
    const pending = page.waitForResponse(response => new URL(response.url()).pathname.endsWith('/_wangh/edit')
      && response.request().method() === 'POST', { timeout: 60000 });
    void pending.catch(() => {});
    await editor.locator('xpath=..').getByRole('button', { name: /^(Send|发送)$/ }).click();
    const response = await pending;
    assert.equal(response.status(), 200, 'Edited prompt transport failed');
    const envelope = await response.json();
    assert.equal(envelope.result?.ok, true, `Edited prompt rejected: ${envelope.result?.error?.code ?? 'unknown'}`);
    assert.equal(typeof envelope.workspace?.sessionId, 'string', 'Edit did not return a replacement session');
    await frame.waitForFunction(expected => window.__DSH_SESSION_ID__ === expected, envelope.workspace.sessionId, { timeout: 60000 });
    frame = await ready(firstChatId);
    await frame.locator('[data-message-replacing]').waitFor({ state: 'hidden', timeout: 60000 });
    await users.first().getByText(revised, { exact: true }).waitFor({ timeout: 60000 });
    await waitReply(identity.replyMarker);
    assert.equal(report.requests.filter(req => req.method === 'POST' && req.path.endsWith('/_wangh/edit')).length, 1);
    assert.equal(await originalFrame.evaluate(element => element === document.querySelector('iframe[data-dsh-conversation]')), true,
      'Editing replaced the resident iframe');
    assert.equal(await originalWindow.evaluate(original => original === window), true, 'Editing replaced the resident frame window');
    await recordHome('history-edit-resend');
    report.measurements.editedReply = { admitted: true, residentFrameRetained: true };
    await shot('plugins-edited-reply');
    await originalFrame.dispose();
    await originalWindow.dispose();
  }), 'History edit/resend failed');
  assert(await step('plugins-rewind-earlier-message', async () => {
    const second = `${identity.prompt} second turn`;
    const revised = `${identity.prompt} edited`;
    await editorFor(frame).fill(second);
    await sendPrompt();
    await frame.locator('[data-chat-flow]').first().getByText(identity.replyMarker, { exact: false }).nth(1)
      .waitFor({ state: 'visible', timeout: 60000 });
    await waitReply(identity.replyMarker);
    const users = frame.locator('[data-chat-flow-kind="user"]');
    assert.equal(await users.count(), 2);
    const edit = { name: /^(Edit message|编辑消息)$/ };
    const rewind = { name: /^(Rewind to this message|回退到此消息)$/ };
    assert.equal(await users.first().getByRole('button', edit).count(), 0);
    assert.equal(await users.last().getByRole('button', rewind).count(), 0);
    await users.last().getByRole('button', edit).waitFor();
    const trigger = users.first().getByRole('button', rewind);
    const dialog = frame.getByRole('dialog', { name: /^(Rewind to this message|回退到这条消息)$/ });
    await users.first().hover();
    await trigger.click();
    await dialog.getByRole('button', { name: /^(Cancel|取消)$/ }).click();
    assert.equal(await users.count(), 2);
    assert.equal(report.requests.filter(req => req.path.includes('/api/dsh-rewind/v1/')).length, 0);
    const current = await frame.evaluate(() => window.__DSH_SESSION_ID__);
    await trigger.click();
    await shot('plugins-rewind-confirm');
    await dialog.getByRole('button', { name: /Rewind conversation only|仅回退对话/ }).click();
    await frame.waitForFunction(expected => document.querySelector('[data-composer-input]')?.innerText.trim() === expected,
      revised, { timeout: 15000 });
    await users.first().waitFor({ state: 'hidden', timeout: 15000 });
    const calls = report.requests.filter(req => req.path.includes('/api/dsh-rewind/v1/'));
    assert.deepEqual(calls.map(req => [req.path.split('/').at(-1), req.status]), [['preview', 200], ['commit', 200]]);
    assert.equal(await frame.evaluate(() => window.__DSH_SESSION_ID__), current);
    await shot('plugins-rewind-refilled');
    const replacement = `${identity.prompt} resent after rewind`;
    await editorFor(frame).fill(replacement);
    await sendPrompt();
    await waitReply(identity.replyMarker);
    assert.equal(new URL(page.url()).pathname, `/c/${firstChatId}`);
    await page.reload({ waitUntil: 'domcontentloaded' });
    frame = await ready(firstChatId);
    await waitReply(identity.replyMarker);
    const restored = frame.locator('[data-chat-flow-kind="user"]');
    assert.equal(await restored.count(), 1);
    await restored.getByText(replacement, { exact: true }).waitFor();
    await restored.getByRole('button', edit).waitFor();
    await recordHome('history-rewind-reload');
    await shot('plugins-rewind-reloaded');
  }), 'Earlier message rewind failed');
  assert(await step('plugins-no-native-home-during-history-send-edit', async () => {
    for (const trace of report.measurements.nativeHome)
      assert.equal(trace.visibleHistoryHeroFrames, 0, `Native blank home was visible at ${trace.checkpoint}`);
  }), 'Native blank home flashed during history/send/edit');
  assert.deepEqual(report.pageErrors, [], 'Plugin acceptance emitted browser page errors');
  assert.equal(report.consoleErrors.filter(error => /Failed to load plugins|missed the module table|Could not load trajectory/.test(error)).length, 0,
    'Plugin loading failed in the browser console');
}

try {
  page = await newContext({ clockSkewMs: suite === 'assembled-repair' ? 7 * 86400000 : 0 });
  if (suite === 'plugin-chunks') {
    await pluginChunks();
  } else if (suite === 'assembled-current') {
    await assembledCurrent();
  } else if (suite === 'assembled-repair') {
    await assembledRepair();
  } else if (suite === 'reference') {
    await page.goto(origin, { waitUntil: 'domcontentloaded' });
    await dismissWelcome();
    await page.locator('a[href^="/c/"]').first().click();
    frame = await ready();
    await step('existing-executor-file-typed-reference', async () => {
      await clearFixtureDraft();
      const requestOffset = report.requests.length;
      const editor = editorFor(frame);
      await editor.click();
      await editor.pressSequentially('@acceptance-notes');
      const suggestion = frame.locator('[data-trigger-menu]').getByRole('option').filter({ hasText: 'acceptance-notes.txt' }).first();
      await suggestion.waitFor({ state: 'visible', timeout: 15000 });
      await shot('typed-reference-candidates');
      await suggestion.click();
      assert((await editor.innerText()).includes('acceptance-notes.txt'), 'Typed @ candidate did not insert the existing Executor file');
      await shot('typed-reference-inserted');
      report.measurements.typedReference = { filename: 'acceptance-notes.txt', candidateVisible: true, inserted: true,
        listResponses: report.requests.slice(requestOffset).filter(request => request.path.endsWith('/fileReferences/list'))
          .map(request => ({ method: request.method, status: request.status, responseMs: request.responseMs })) };
      await clearFixtureDraft();
    });
  } else if (suite === 'followup-files') {
    await page.goto(origin, { waitUntil: 'domcontentloaded' });
    await dismissWelcome();
    await page.locator('a[href^="/c/"]').first().click();
    frame = await ready();
    await step('default-upload-reference-files-sidebar-terminal-themes', () => workspaceFiles({ defaultWorkspace: true, terminalThemes: true }));
  } else if (suite === 'followup') {
    await page.goto(origin, { waitUntil: 'domcontentloaded' });
    await dismissWelcome();
    await clickNew('followupNew');
    await step('emoji-reply-stream-stability-30s', emojiStreamStability);
    await step('default-upload-reference-files-sidebar-terminal-themes', () => workspaceFiles({ defaultWorkspace: true, terminalThemes: true }));
  } else if (suite === 'layout') {
    await page.goto(origin, { waitUntil: 'domcontentloaded' });
    await dismissWelcome();
    await page.locator('a[href^="/c/"]').first().click();
    frame = await ready();
    await editorFor(frame).fill('host-acceptance-marker wide table regression');
    await sendPrompt();
    await waitReply(identity.replyMarker);
    await step('code-source-preview', codeSourcePreview);
    await step('workspace-upload-preview-download', workspaceFiles);
  } else if (suite === 'workspace') {
    await page.goto(origin, { waitUntil: 'domcontentloaded' });
    await dismissWelcome();
    frame = await ready();
    await step('workspace-upload-preview-download', workspaceFiles);
  } else {
  const booted = await step('cold-new', async () => {
    const start = performance.now();
    await page.goto(origin, { waitUntil: 'domcontentloaded' });
    await dismissWelcome();
    await clickNew('coldNew');
    report.measurements.blankWorkspaceAlignment = await frame.getByRole('button', { name: /^(Choose workspace|选择工作区)$/ }).evaluate(button => {
      const row = button.closest('[class*="heroWorkspaceControls"]').getBoundingClientRect();
      const card = document.querySelector('[data-composer-card]').getBoundingClientRect();
      return { rowLeft: row.left, rowWidth: row.width, rowBottom: row.bottom, cardLeft: card.left, cardWidth: card.width, cardTop: card.top };
    });
    const alignment = report.measurements.blankWorkspaceAlignment;
    assert(Math.abs(alignment.rowLeft - alignment.cardLeft) <= 2 && Math.abs(alignment.rowWidth - alignment.cardWidth) <= 2,
      'Blank workspace row and composer card do not share the same width');
    assert(alignment.rowBottom <= alignment.cardTop + 1, 'Workspace row overlaps the composer card');
    report.measurements.coldHostNavigation = { ms: performance.now() - start, includesHostNavigation: true };
    await shot('light-en-new');
  });
  const sent = booted && await step('mock-first-reply', async () => {
    assert(identity.modelLabel && identity.replyMarker, 'Fixture modelLabel/replyMarker required before submitting');
    await frame.getByRole('button', { name: new RegExp(identity.modelLabel.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')) }).waitFor({ state: 'visible' });
    await editorFor(frame).fill(identity.prompt ?? 'host-acceptance-marker prompt');
    const start = await page.evaluate(() => performance.now());
    await sendPrompt();
    await frame.getByText(identity.replyMarker, { exact: false }).first().waitFor({ state: 'visible', timeout: 60000 });
    report.measurements.firstReply = { ms: await page.evaluate(() => performance.now()) - start };
    await waitReply(identity.replyMarker);
    await page.waitForURL('**/c/**');
    firstChatId = new URL(page.url()).pathname.split('/c/')[1];
    assert(firstChatId, 'Sent conversation did not acquire a host chat id');
    await shot('light-en-reply');
  });
  if (sent) await step('warm-new-history-five-samples', async () => {
    const fresh = [];
    const history = [];
    for (let sample = 1; sample <= 5; sample++) {
      await clickNew(`warmNew${sample}`);
      await historyClick(firstChatId, `warmHistory${sample}`);
      await frame.getByText(identity.replyMarker, { exact: false }).first().waitFor();
      fresh.push(report.measurements[`warmNew${sample}`].ms);
      history.push(report.measurements[`warmHistory${sample}`].ms);
    }
    const summarize = values => {
      const sorted = [...values].sort((a, b) => a - b);
      return { count: values.length, samplesMs: values, medianMs: sorted[Math.floor(sorted.length / 2)], minMs: sorted[0], maxMs: sorted.at(-1) };
    };
    report.measurements.warmNew = summarize(fresh);
    report.measurements.warmHistory = summarize(history);
    await shot('warm-history');
  });
  if (booted) await step('settings-dark', async () => {
    await openSettings();
    await selectSetting('theme-setting', /^(Dark|暗色|深色)$/);
    await page.waitForFunction(() => document.documentElement.classList.contains('dark'));
    await shot('settings-dark-en');
    await closeSettings();
    await frame.waitForFunction(() => document.body.hasAttribute('data-ds-dark-theme'));
    await shot('dark-en-conversation');
  });
  if (suite === 'full' && sent) {
    const historyReady = await step('cold-history', async () => {
      const warmPage = page;
      page = await newContext();
      const start = performance.now();
      await page.goto(`${origin}/c/${firstChatId}`, { waitUntil: 'domcontentloaded' });
      await dismissWelcome();
      frame = await ready(firstChatId);
      await frame.getByText(identity.replyMarker, { exact: false }).first().waitFor();
      report.measurements.coldHistory = { ms: performance.now() - start, freshBrowserContext: true };
      await shot('cold-history');
      await warmPage.close();
    });
    assert(historyReady, 'Cold history was not ready; remaining dependent visual steps were not run');
    await step('three-widths', async () => {
      const widths = [];
      for (const [value, label] of [['standard', /^(Standard|标准)$/], ['wide', /^(Wider|较宽)$/], ['full', /^(Full width|全宽)$/]]) {
        await openSettings();
        await selectSetting('conversation-width', label);
        await closeSettings();
        await frame.waitForFunction(expected => {
          const value = document.documentElement.style.getPropertyValue('--dsh-chat-user-width');
          return expected === 'standard' ? value === '' : expected === 'wide' ? value.includes('80%') : value.includes('100%');
        }, value);
        const sizes = await frame.locator('[data-chat-following-tail] > [data-chat-flow], [data-chat-flow]').first().evaluate(element => {
          const rect = element.getBoundingClientRect();
          const container = element.parentElement.getBoundingClientRect();
          return { width: rect.width, available: container.width, left: rect.left, right: rect.right,
            composerWidth: document.querySelector('[data-composer-card]')?.getBoundingClientRect().width };
        });
        assert(sizes.width <= sizes.available + 1, 'Transcript exceeds available conversation area');
        if (value === 'standard') assert(Math.abs(sizes.width - Math.min(748, sizes.available - 32)) <= 2, `Standard prose width is ${sizes.width}`);
        widths.push({ value, ...sizes });
        await shot(`width-${value}`);
      }
      assert(widths[1].width >= widths[0].width && widths[2].width >= widths[1].width, 'Width choices do not expand the real transcript');
      report.measurements.widths = widths;
      await openSettings();
      await selectSetting('conversation-width', /^(Standard|标准)$/);
      await closeSettings();
    });
    await step('four-menus', async () => {
      report.measurements.menus = {};
      report.measurements.menus.upload = await menuCapture('upload', frame.getByRole('button', { name: /^(Add attachments|添加附件)$/ }));
      report.measurements.menus.permission = await menuCapture('permission', frame.getByRole('button', { name: /^(Access mode, current:|访问模式)/ }));
      report.measurements.menus.mode = await menuCapture('mode', frame.locator('button[data-mode]'));
      report.measurements.menus.extensions = await menuCapture('extensions', frame.getByRole('button', { name: /^(Extensions|拓展)$/ }));
      const radii = Object.values(report.measurements.menus).map(menu => menu.radius);
      assert.equal(new Set(radii).size, 1, 'The four menus use different corner radii');
    });
    await step('attachment-menu-and-slash-plain-text', attachmentMenuAndSlashText);
    await step('editor-expand-shortcuts', async () => {
      const editor = editorFor(frame);
      try {
        const draft = 'Acceptance draft line one\nAcceptance draft line two';
        await editor.fill(draft);
        await editor.evaluate(element => { window.__acceptanceEditor = element; });
        const initial = await frame.locator('[data-input-scroll]').boundingBox();
        const expandButton = frame.getByRole('button', { name: /^(Expand input|展开输入框)$/ });
        const card = await frame.locator('[data-composer-card]').boundingBox();
        const button = await expandButton.boundingBox();
        assert(button.y - card.y >= 0 && button.y - card.y <= 16
          && card.x + card.width - button.x - button.width >= 0
          && card.x + card.width - button.x - button.width <= 20, 'Collapsed expand action is not at the card top right');
        await expandButton.click();
        await frame.waitForFunction(() => {
          const scroll = document.querySelector('[data-input-scroll]');
          return scroll && Math.abs(scroll.getBoundingClientRect().height - Math.min(400, Math.max(120, innerHeight - 220))) <= 1;
        });
        const expanded = await frame.locator('[data-input-scroll]').boundingBox();
        const topbar = await frame.locator('[data-composer-expand-controls]').boundingBox();
        assert(topbar.y + topbar.height <= expanded.y + 1, 'Expanded controls are not in a separate row above the editor');
        assert(expanded.height > initial.height, 'Expand control did not enlarge the editor scrollport');
        assert(await editor.evaluate(element => element === window.__acceptanceEditor), 'Expand remounted the editor');
        assert.equal(await editor.innerText(), draft);
        await editor.press('Control+a');
        assert.equal(await editor.evaluate(() => getSelection()?.toString()), draft, 'Ctrl+A escaped the draft editor');
        await editor.press('End');
        await editor.press('Shift+ArrowLeft');
        assert.equal((await editor.evaluate(() => getSelection()?.toString()))?.length, 1, 'Shift+Arrow did not extend native selection');
        await editor.press('End');
        await editor.press('Shift+Enter');
        await editor.pressSequentially('new line');
        assert((await editor.innerText()).includes('\nnew line'), 'Shift+Enter did not insert a line break');
        await shot('editor-expanded');
        await frame.getByRole('button', { name: /^(Collapse input|收起输入框)$/ }).click();
        assert(await editor.evaluate(element => element === window.__acceptanceEditor), 'Collapse remounted the editor');
      } finally {
        const collapse = frame.getByRole('button', { name: /^(Collapse input|收起输入框)$/ });
        if (await collapse.isVisible()) await collapse.click();
        await clearFixtureDraft();
      }
    });
    await step('pasted-attachment-hover', async () => {
      await clearFixtureDraft();
      try {
        await openSettings();
        const toggle = page.locator('#tab-general [aria-labelledby="large-text-file-label"]');
        if (await toggle.getAttribute('aria-checked') === 'false') await toggle.click();
        await selectSetting('pasted-text-limit', '512');
        await closeSettings();
        const draft = 'Acceptance pasted text. '.repeat(40);
        await editorFor(frame).click();
        await editorFor(frame).evaluate((element, text) => {
          const clipboardData = new DataTransfer();
          clipboardData.setData('text/plain', text);
          element.dispatchEvent(new ClipboardEvent('paste', { clipboardData, bubbles: true, cancelable: true }));
        }, draft);
        const restore = frame.getByRole('button', { name: /^(Paste as text|按文本粘贴|粘贴为文本)$/ });
        await restore.waitFor({ state: 'attached' });
        const card = restore.locator('..');
        await card.hover();
        const metadata = await card.locator('button').first().locator('span').last().evaluate(element => getComputedStyle(element).visibility);
        assert.equal(metadata, 'hidden', 'Pasted attachment metadata overlaps the restore-text control');
        assert.equal(await restore.evaluate(element => getComputedStyle(element).opacity), '1');
        await shot('pasted-attachment-hover');
        await restore.click();
        await frame.waitForFunction(text => document.querySelector('[data-composer-input]')?.innerText.trim() === text.trim(), draft);
        assert.equal((await editorFor(frame).innerText()).trim(), draft.trim());
      } finally {
        await clearFixtureDraft();
      }
    });
    await step('single-turn-ruler', async () => {
      const rail = frame.getByRole('navigation', { name: /^(Turn navigation|轮次导航)$/ });
      await rail.waitFor();
      assert.equal(await rail.getByRole('button').count(), 1, 'Single completed turn must retain one left ruler mark');
      const railBox = await rail.boundingBox();
      const prose = await frame.locator('[data-chat-flow]').first().boundingBox();
      assert(railBox.x < prose.x, 'Ruler is not left of the transcript');
      await shot('single-turn-ruler');
    });
    await step('code-source-preview', codeSourcePreview);
    await step('settings-input-code-consumers', async () => {
      await openSettings();
      await selectSetting('enter-key-behavior-label', 'Ctrl+Enter');
      const wrap = page.locator('#tab-general [role="switch"][aria-labelledby="wrapCodeBlocks"]');
      if (await wrap.getAttribute('aria-checked') !== 'true') await wrap.click();
      await selectSetting('collapseCodeBlocks', /^(Collapsed|折叠)$/);
      await closeSettings();
      await frame.locator('.md-code-block[data-wrapped="true"][data-collapsed="true"]').first().waitFor();
      const before = await frame.locator('[data-chat-flow-kind="user"]').count();
      await editorFor(frame).fill('Keyboard setting assertion');
      await editorFor(frame).press('End');
      await editorFor(frame).press('Enter');
      await editorFor(frame).pressSequentially('second line');
      assert((await editorFor(frame).innerText()).includes('\nsecond line'), 'Ctrl+Enter preference did not make plain Enter insert a line break');
      assert.equal(await frame.locator('[data-chat-flow-kind="user"]').count(), before, 'Plain Enter sent despite Ctrl+Enter preference');
      await shot('settings-consumers');
      await editorFor(frame).fill('');
      await openSettings();
      await selectSetting('enter-key-behavior-label', 'Enter');
      await page.locator('#tab-general [role="switch"][aria-labelledby="wrapCodeBlocks"]').click();
      await selectSetting('collapseCodeBlocks', /^(Expanded|展开)$/);
      await closeSettings();
      await frame.locator('.md-code-block[data-wrapped="false"][data-collapsed="false"]').first().waitFor();
    });
    await step('edit-message', async () => {
      const user = frame.locator('[data-chat-flow-kind="user"]').last();
      const oldTurn = await user.getAttribute('data-chat-turn');
      await user.hover();
      await user.getByRole('button', { name: /^(Edit message|编辑消息)$/ }).click();
      const textarea = frame.getByRole('textbox', { name: /^(Edit message|编辑消息)$/ });
      const edited = `${identity.prompt ?? 'host-acceptance-marker prompt'} edited`;
      await textarea.fill(edited);
      await textarea.press('Control+a');
      assert.equal(await textarea.inputValue(), edited);
      await textarea.press('Control+Enter');
      await frame.locator('[data-message-replacing]').waitFor({ state: 'hidden', timeout: 60000 });
      frame = await ready();
      await frame.getByText(edited, { exact: true }).waitFor({ state: 'visible', timeout: 60000 });
      await waitReply(identity.replyMarker);
      assert(oldTurn, 'Fixture user message has no turn identity');
      assert.equal(await frame.locator(`[data-turn-process="${oldTurn}"], [data-turn-tail="${oldTurn}"]`).count(), 0,
        'Editing the fixture first prompt retained an empty old turn header or usage tail');
      const ruler = frame.getByRole('navigation', { name: /^(Turn navigation|轮次导航)$/ });
      assert.equal(await ruler.getByRole('button', { name: new RegExp(`^(Jump to turn ${oldTurn}|跳转到第 ${oldTurn} 轮)$`) }).count(), 0,
        'Editing the fixture first prompt retained the empty old ruler mark');
      await shot('edited-message');
    });
    await step('branch', async () => {
      const before = new URL(page.url()).pathname;
      const branch = frame.getByRole('button', { name: /^(Branch into a new conversation|在新对话中分支)$/ }).last();
      await branch.scrollIntoViewIfNeeded();
      await branch.click();
      await page.waitForURL(url => url.pathname.startsWith('/c/') && url.pathname !== before, { timeout: 60000 });
      frame = await ready(new URL(page.url()).pathname.split('/c/')[1]);
      await frame.getByText(identity.replyMarker, { exact: false }).first().waitFor();
      await shot('branch');
    });
    await step('chat-work-switch', async () => {
      for (const [name, value] of [['Work', 'standard'], ['Chat', 'minimal']]) {
        const originalFrame = await activeFrame().elementHandle();
        const editor = editorFor(frame);
        await editor.evaluate(element => { window.__modeSwitchEditor = element; });
        const beforeCard = await frame.locator('[data-composer-card]').boundingBox();
        const beforeEditor = await editor.boundingBox();
        await frame.locator('button[data-mode]').click();
        const response = page.waitForResponse(response => /\/api\/agentPresets[/.]select$/.test(new URL(response.url()).pathname) && response.request().method() === 'POST');
        await frame.getByRole('menuitem', { name: new RegExp(`^${name}`) }).click();
        assert.equal((await response).status(), 200);
        await frame.locator(`button[data-mode="${value}"]`).waitFor();
        assert.equal(await frame.locator('button[data-mode]').isDisabled(), false);
        await frame.evaluate(() => new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve))));
        const afterCard = await frame.locator('[data-composer-card]').boundingBox();
        const afterEditor = await editor.boundingBox();
        assert(await originalFrame.evaluate(element => element === document.querySelector('iframe[data-dsh-conversation]')), 'Mode selection replaced the resident iframe');
        assert(await editor.evaluate(element => element === window.__modeSwitchEditor), 'Mode selection remounted the editor');
        for (const dimension of ['x', 'y', 'width', 'height']) {
          assert(Math.abs(afterCard[dimension] - beforeCard[dimension]) <= 2, `Mode selection shifted composer ${dimension}`);
          assert(Math.abs(afterEditor[dimension] - beforeEditor[dimension]) <= 2, `Mode selection shifted editor ${dimension}`);
        }
        (report.measurements.modeGeometry ??= []).push({ mode: name, beforeCard, afterCard, beforeEditor, afterEditor });
        if (value === 'standard') {
          const before = await frame.locator('[data-chat-flow-kind="user"]').count();
          await editorFor(frame).fill(`${identity.prompt ?? 'host-acceptance-marker prompt'} Work completion`);
          await sendPrompt();
          await frame.waitForFunction(count => document.querySelectorAll('[data-chat-flow-kind="user"]').length > count, before, { timeout: 60000 });
          await waitReply(identity.replyMarker);
          await frame.locator('[data-chat-running]').waitFor({ state: 'hidden', timeout: 60000 });
        }
        await shot(`mode-${name.toLowerCase()}`);
      }
    });
    await step('streaming-formula-multiple-turns', async () => {
      const nextTurn = await frame.locator('[data-chat-turn]').evaluateAll(elements => Math.max(0, ...elements.map(element => Number(element.getAttribute('data-chat-turn')) || 0)) + 1);
      await editorFor(frame).fill(`${identity.prompt ?? 'host-acceptance-marker prompt'} second turn`);
      await sendPrompt();
      await frame.waitForFunction(turn => {
        const blocks = document.querySelectorAll(`[data-chat-turn="${turn}"] .katex`);
        return blocks.length > 0 && document.querySelector('[data-chat-running]');
      }, nextTurn, { timeout: 15000 });
      await shot('formula-while-streaming');
      await waitReply(identity.replyMarker);
      const marks = frame.getByRole('navigation', { name: /^(Turn navigation|轮次导航)$/ }).getByRole('button');
      assert(await marks.count() >= 2, 'Multiple turns did not add ruler marks');
      const first = await marks.first().boundingBox();
      const last = await marks.last().boundingBox();
      await page.mouse.move(first.x + first.width / 2, first.y + first.height / 2);
      await page.mouse.down();
      await page.mouse.move(last.x + last.width / 2, last.y + last.height / 2, { steps: 8 });
      await page.mouse.up();
      await shot('multiple-turn-ruler');
    });
    await step('locale-theme-matrix', async () => {
      for (const [locale, label] of [['zh', '简体中文'], ['en', 'English']]) {
        await openSettings();
        await selectSetting('language-setting', label);
        await closeSettings();
        await frame.waitForFunction(language => document.documentElement.lang.startsWith(language), locale);
        for (const [theme, label, dark] of [['light', /^(Light|浅色)$/, false], ['dark', /^(Dark|暗色)$/, true]]) {
          await changeTheme(label, dark);
          await shot(`${theme}-${locale}-full`);
          for (const [name, trigger] of [
            ['upload', frame.getByRole('button', { name: /^(Add attachments|添加附件)$/ })],
            ['permission', frame.getByRole('button', { name: /^(Access mode, current:|访问模式)/ })],
            ['mode', frame.locator('button[data-mode]')],
            ['extensions', frame.getByRole('button', { name: /^(Extensions|拓展)$/ })],
          ]) {
            await trigger.click();
            await frame.getByRole('menu').filter({ visible: true }).first().waitFor();
            await shot(`${theme}-${locale}-menu-${name}`);
            await trigger.click();
          }
        }
      }
    });
    await step('high-contrast-consumer', async () => {
      const inspect = () => frame.evaluate(() => {
        const style = getComputedStyle(document.body);
        return { enabled: document.documentElement.hasAttribute('data-wangh-high-contrast'),
          primary: style.getPropertyValue('--dsw-alias-label-primary').trim(),
          tertiary: style.getPropertyValue('--dsw-alias-label-tertiary').trim(),
          actionsOpacity: style.getPropertyValue('--dsh-message-actions-resting-opacity').trim() };
      });
      await openSettings();
      const toggle = page.locator('#tab-general [role="switch"][aria-labelledby="highContrastMode"]');
      if (await toggle.getAttribute('aria-checked') === 'true') await toggle.click();
      await closeSettings();
      const before = await inspect();
      await openSettings();
      await toggle.click();
      await closeSettings();
      await frame.waitForFunction(() => document.documentElement.hasAttribute('data-wangh-high-contrast'));
      const enabled = await inspect();
      assert.equal(enabled.tertiary, enabled.primary, 'High contrast did not strengthen the consumed text token');
      assert.equal(enabled.actionsOpacity, '1', 'High contrast did not expose resting message actions');
      await shot('high-contrast-enabled');
      await openSettings();
      await toggle.click();
      await closeSettings();
      await frame.waitForFunction(() => !document.documentElement.hasAttribute('data-wangh-high-contrast'));
      const restored = await inspect();
      assert.equal(restored.tertiary, before.tertiary, 'High contrast did not restore the previous palette');
      report.measurements.highContrast = { before, enabled, restored };
    });
    await step('locale-draft-preservation', async () => {
      const draft = 'Unsent acceptance draft must survive language changes.';
      await editorFor(frame).fill(draft);
      for (const [locale, label] of [['zh', '简体中文'], ['en', 'English']]) {
        await openSettings();
        await selectSetting('language-setting', label);
        await closeSettings();
        await frame.waitForFunction(language => document.documentElement.lang.startsWith(language), locale);
        assert.equal(await editorFor(frame).innerText(), draft, `Switching to ${locale} discarded the unsent draft`);
      }
      await editorFor(frame).fill('');
    });
    await step('settings-close-and-reopen', async () => {
      await openSettings();
      await shot('settings-reopened-first');
      await closeSettings();
      await openSettings();
      await page.locator('#tab-general').waitFor();
      await shot('settings-reopened-second');
      await closeSettings();
    });
    await step('narrow-viewport-large-text', async () => {
      await page.setViewportSize({ width: 900, height: 1000 });
      await openSettings();
      await selectSetting('ui-scale-label', '150%');
      await closeSettings();
      await frame.waitForFunction(() => document.documentElement.style.getPropertyValue('--app-text-scale') === '1.5');
      const card = await frame.locator('[data-composer-card]').boundingBox();
      const iframe = await activeFrame().boundingBox();
      assert(card.x >= iframe.x && card.x + card.width <= iframe.x + iframe.width + 1, 'Large text composer overflows the narrow frame');
      const overflow = await frame.evaluate(() => ({ document: document.documentElement.scrollWidth - document.documentElement.clientWidth,
        composer: (() => { const element = document.querySelector('[data-composer-card]'); return element.scrollWidth - element.clientWidth; })() }));
      assert(overflow.document <= 1 && overflow.composer <= 1, 'Narrow large-text layout has horizontal overflow');
      await frame.getByRole('button', { name: /^(Expand input|展开输入框)$/ }).click();
      await shot('900px-150percent-expanded');
      await frame.getByRole('button', { name: /^(Collapse input|收起输入框)$/ }).click();
      for (const [name, trigger] of [
        ['upload', frame.getByRole('button', { name: /^(Add attachments|添加附件)$/ })],
        ['permission', frame.getByRole('button', { name: /^(Access mode, current:|访问模式)/ })],
        ['mode', frame.locator('button[data-mode]')],
        ['extensions', frame.getByRole('button', { name: /^(Extensions|拓展)$/ })],
      ]) await menuCapture(`900px-150percent-${name}`, trigger);
      await openSettings();
      await selectSetting('ui-scale-label', '100%');
      await closeSettings();
      await page.setViewportSize({ width: 1440, height: 1000 });
    });
    await step('history-search', searchHistory);
    await step('pending-file-previews', pendingFilePreviews);
    await step('workspace-upload-preview-download', workspaceFiles);
  }
  }
} catch (error) {
  report.fatal = clean(error.stack ?? error);
} finally {
  report.finished = new Date().toISOString();
  report.status = report.fatal || report.steps.some(step => step.status === 'failed') ? 'failed' : 'passed';
  save();
  await browser.close();
  process.stdout.write(`${report.status.toUpperCase()} ${phase}: ${report.steps.filter(step => step.status === 'passed').length}/${report.steps.length} steps; ${path.join(output, 'report.json')}\n`);
}
if (report.status !== 'passed') process.exitCode = 1;
