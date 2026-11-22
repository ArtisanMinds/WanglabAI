import assert from 'node:assert/strict';
import * as Y from 'yjs';
import { launchChromium } from './chromium.mjs';
import { mountWritingFixture, pasteWritingText } from './writing-fixture.mjs';

const browser = await launchChromium();
const context = await browser.newContext({ viewport: { width: 1440, height: 940 }, hasTouch: true });
const projectId = 'proofreading';
const name = 'Proofreading project';
const word = 'quasifibril';
const spellingRule = 'MORFOLOGIK_RULE_EN_US';
const spellingMessage = 'Possible spelling mistake found.';
const articleMessage = "Use 'a' instead of 'an' if the following word doesn't start with a vowel sound, e.g. 'a sentence', 'a university'.";
const commaRule = 'COMMA_PARENTHESIS_WHITESPACE';
const commaMessage = 'Put a space after the comma, but not before the comma.';
const initial = `Source an error. Middle here ,there. Another real sentence. Source an example. A ${word} meets a ${word}.\n` +
  Array.from({length: 3200}, (_, i) => `Unreported occurrence an example at line ${i}.\n`).join('');
const doc = new Y.Doc();
const body = doc.getText('source');
body.insert(0, initial);
const secondaryPath = 'glossary.tex';
const secondarySource = `Our term is ${word}.`;
const secondaryDoc = new Y.Doc();
secondaryDoc.getText('source').insert(0, secondarySource);
let revision = 1;
let savedContent = initial;
let batch = null;
let secondaryBatch = spellingIssues(secondarySource);
const sockets = new Set();
const secondarySockets = new Set();
const errors = [];
const dictionaryRequests = [];
let checks = 0;
let compiles = 0;
const firstCompileGate = Promise.withResolvers();
let releaseCheck;
let postponeCheck = false;
const bothCorrections = Promise.withResolvers();
let correctionRequests = 0;

function issue(text, issueText, rule, kind, message, suggestions) {
  const from = text.indexOf(issueText);
  return from < 0 ? [] : [{rule,kind,message,suggestions,matched_text:issueText.slice(0,2),
    line:1,column:from+1,span:{char_start:from,char_end:from+2}}];
}
function spellingIssues(text) {
  return [...text.matchAll(new RegExp(word, 'g'))].map(({index}) => ({rule:spellingRule,kind:'Spelling',
    message:spellingMessage,suggestions:[],matched_text:word,line:1,column:index+1,
    span:{char_start:index,char_end:index+word.length}}));
}
function snapshot() {
  return {type:'proofreading',path:'main.tex',revision,items:batch};
}
function broadcast(message) {
  for (const socket of sockets) socket.send(JSON.stringify(message));
}
function saved() {
  return {type:'saved',path:'main.tex',revision,updated_at:revision,content:savedContent,size_bytes:savedContent.length};
}
async function mount(editable = true, initialReady) {
  const page = await context.newPage();
  page.setDefaultTimeout(8000);
  page.on('pageerror', error => errors.push(error.message));
  await page.routeWebSocket(/\/collaboration\?/, socket => {
    if (new URL(socket.url()).searchParams.get('path') === secondaryPath) {
      socket.onMessage(message => {
        if (typeof message !== 'string') {
          Y.applyUpdate(secondaryDoc,new Uint8Array(message));
          return;
        }
        if (!JSON.parse(message).token) return;
        secondarySockets.add(socket);
        socket.send(JSON.stringify({type:'ready',path:secondaryPath,revision:1,content:secondarySource,updated_at:1,size_bytes:secondarySource.length,epoch:'glossary'}));
        socket.send(Buffer.from(Y.encodeStateAsUpdate(secondaryDoc)));
        socket.send(JSON.stringify({type:'proofreading',path:secondaryPath,revision:1,items:secondaryBatch}));
      });
      socket.onClose(() => secondarySockets.delete(socket));
      return;
    }
    let closed = false;
    socket.onMessage(async message => {
      if (typeof message !== 'string') {
        Y.applyUpdate(doc, new Uint8Array(message));
        for (const peer of sockets) if (peer !== socket) peer.send(message);
        return;
      }
      const command = JSON.parse(message);
      if (command.token) {
        const closeCode = await initialReady;
        if (closed) return;
        if (closeCode) { socket.close({code:closeCode}); return; }
        sockets.add(socket);
        socket.send(JSON.stringify({...saved(),type:'ready',epoch:'test'}));
        socket.send(Buffer.from(Y.encodeStateAsUpdate(doc)));
        socket.send(JSON.stringify(snapshot()));
      } else if (command.type === 'save' || command.type === 'correct') {
        if (command.type === 'correct') {
          if (++correctionRequests === 2) bothCorrections.resolve();
          await bothCorrections.promise;
          const points = Array.from(command.content);
          const left = points.slice(0, command.start).join('');
          const right = points.slice(command.end).join('');
          const corrected = left + command.replacement + right;
          const current = body.toString();
          if (current !== command.content && current !== corrected) {
            socket.send(JSON.stringify({type:'error',requestId:command.requestId,status:409,detail:'The source changed.'}));
            return;
          }
          if (current === command.content && current !== corrected) {
            const previous = Y.encodeStateVector(doc);
            doc.transact(() => {
              body.delete(left.length,current.length-left.length-right.length);
              body.insert(left.length,command.replacement);
            });
            const update = Buffer.from(Y.encodeStateAsUpdate(doc,previous));
            for (const peer of sockets) peer.send(update);
          }
        }
        if (savedContent === body.toString()) {
          socket.send(JSON.stringify({...saved(),requestId:command.requestId}));
        } else {
          savedContent = body.toString();
          revision++;
          batch = null;
          for (const peer of sockets) peer.send(JSON.stringify({...saved(), requestId: peer === socket ? command.requestId : undefined}));
          broadcast(snapshot());
        }
      }
    });
    socket.onClose(() => { closed = true; sockets.delete(socket); });
  });
  await page.routeWebSocket(/\/presence$/, socket => socket.onMessage(() => {}));
  await page.route('https://writing.invalid/**', async route => {
    const { pathname, searchParams } = new URL(route.request().url());
    const project = {id:projectId,title:name,owner_id:'owner',group_id:'lab',shared:true,editable,members:[],size_bytes:1,updated_at:revision,entry:'main.tex',
      figures:[],files:[{path:'main.tex',revision,content:savedContent},{path:secondaryPath,revision:1,content:secondarySource}]};
    if (pathname === '/') return route.fulfill({contentType:'text/html',body:'<!doctype html><body></body>'});
    if (pathname.endsWith('/invitations')) return route.fulfill({json:{items:[]}});
    if (pathname.endsWith('/projects')) return route.fulfill({json:{items:[project]}});
    if (pathname.endsWith('/' + projectId)) return route.fulfill({json:project});
    if (pathname.endsWith('/preview')) return route.fulfill({status:204});
    if (pathname.endsWith('/compile')) {
      compiles++;
      if (compiles === 1) await firstCompileGate.promise;
      return route.fulfill({contentType:'application/pdf',body:'%PDF-1.4\n%%EOF',headers:{'X-Preview-Key':'test'}});
    }
    if (pathname.endsWith('/tools/lint/skip')) {
      const { span, rule } = route.request().postDataJSON();
      batch = batch.filter(item => item.rule !== rule || item.span.char_start !== span.char_start);
      broadcast(snapshot());
      return route.fulfill({json:{items:batch}});
    }
    if (pathname.endsWith('/tools/lint/dictionary')) {
      dictionaryRequests.push(route.request().postDataJSON());
      batch = batch.filter(item => item.kind !== 'Spelling' || item.matched_text !== word);
      secondaryBatch = secondaryBatch.filter(item => item.kind !== 'Spelling' || item.matched_text !== word);
      broadcast(snapshot());
      for (const socket of secondarySockets) {
        socket.send(JSON.stringify({type:'proofreading',path:secondaryPath,revision:1,items:secondaryBatch}));
      }
      return route.fulfill({json:{items:batch}});
    }
    if (pathname.endsWith('/tools/lint')) {
      if (route.request().method() === 'GET') return route.fulfill({json:{items:searchParams.get('path') === secondaryPath ? secondaryBatch : batch}});
      const requested = route.request().postDataJSON().revisions['main.tex'];
      if (requested !== revision) return route.fulfill({status:409,json:{detail:'Source changed'}});
      if (batch === null) {
        checks++;
        batch = [...issue(savedContent,'an error','EN_A_VS_AN','Grammar',articleMessage,['a']),
          ...issue(savedContent,' ,there',commaRule,'Punctuation',commaMessage,[', ']),
          ...(dictionaryRequests.length ? [] : spellingIssues(savedContent))];
        if (postponeCheck) await new Promise(resolve => releaseCheck = resolve);
        broadcast(snapshot());
      }
      return route.fulfill({json:{items:batch}});
    }
    return route.fulfill({status:404});
  });
  await page.goto('https://writing.invalid/');
  await mountWritingFixture(page);
  await page.getByRole('button',{name,exact:true}).click();
  await page.locator(`.cm-content[contenteditable="${editable && !initialReady}"]`).waitFor();
  return page;
}
try {
  const firstReady = Promise.withResolvers();
  const first = await mount(true, firstReady.promise);
  const firstEditor = first.locator('.cm-content');
  const pasteAndUndo = async marker => {
    await pasteWritingText(first,marker);
    await first.waitForFunction(text => document.querySelector('.cm-content')?.textContent.includes(text), marker);
    await first.keyboard.press('Control+z');
    assert.equal(await firstEditor.textContent().then(text => text.includes(marker)),false);
  };
  const cursor = await firstEditor.locator('.cm-line').first().evaluate(line => {
    const text = document.createTreeWalker(line,NodeFilter.SHOW_TEXT).nextNode();
    const range = document.createRange();
    range.setStart(text,7);
    range.collapse(true);
    const rect = range.getBoundingClientRect();
    return {x:rect.x,y:rect.y+rect.height/2};
  });
  await first.mouse.click(cursor.x,cursor.y);
  await pasteWritingText(first,'collaboration-ready-marker');
  assert.equal(await firstEditor.textContent().then(text => text.includes('collaboration-ready-marker')),false);
  firstReady.resolve();
  await first.locator('.cm-content[contenteditable="true"]').waitFor();
  await first.waitForFunction(() => document.querySelector('.cm-content')?.textContent.startsWith('Source collaboration-ready-markeran error.'));
  await first.keyboard.press('Control+z');
  assert.ok((await firstEditor.textContent()).startsWith('Source an error.'));
  postponeCheck = true;
  const compileRequest = first.waitForRequest(request => request.url().endsWith('/tools/compile'));
  await first.getByRole('button',{name:'Compile',exact:true}).click();
  await compileRequest;
  await firstEditor.click({position:{x:32,y:14}});
  await pasteAndUndo('collaboration-compile-marker');
  firstCompileGate.resolve();
  await first.locator('[data-test-pdf-url]').waitFor({state:'attached'});
  assert.equal(compiles,1);
  await first.getByRole('button',{name:'Compile',exact:true}).isEnabled();
  for (let step=0; !releaseCheck && step<20; step++) await new Promise(resolve => setTimeout(resolve,25));
  assert.ok(releaseCheck);
  releaseCheck();
  postponeCheck = false;
  const marks = page => page.locator('.cm-writing-proofreading');
  const popup = page => page.locator('.cm-writing-proofreading-popup');
  const suggestion = (page, message) => page.getByRole('region',{name:'English proofreading',exact:true})
    .getByTitle(message,{exact:true});
  const firstArticle = marks(first).filter({hasText:'an'});
  await firstArticle.waitFor();
  assert.equal(await firstArticle.count(),1);
  assert.equal(await first.locator('.cm-selectionMatch').count(),0);
  const second = await mount();
  await marks(second).filter({hasText:'an'}).waitFor();
  assert.equal(checks,1);
  await firstArticle.hover();
  await popup(first).getByText(articleMessage,{exact:true}).waitFor();
  await popup(first).getByText('Grammar',{exact:true}).waitFor();
  assert.equal(await popup(first).getByRole('button',{name:'Add to dictionary'}).count(),0);
  const style = () => popup(first).evaluate(element => {
    const css = getComputedStyle(element.closest('.cm-tooltip'));
    return [css.backgroundColor,css.backdropFilter,css.borderRadius];
  });
  assert.deepEqual(await style(),['rgba(255, 255, 255, 0.92)','blur(16px)','12px']);
  await first.evaluate(() => document.documentElement.classList.add('dark'));
  assert.deepEqual(await style(),['rgba(32, 32, 32, 0.94)','blur(16px)','12px']);
  await first.evaluate(() => document.documentElement.classList.remove('dark'));
  const viewer = await mount(false);
  const spelling = page => marks(page).filter({hasText:word});
  await spelling(viewer).first().hover();
  await popup(viewer).getByText(spellingMessage,{exact:true}).waitFor();
  await popup(viewer).getByText('Spelling',{exact:true}).waitFor();
  assert.equal(await popup(viewer).getByRole('button').count(),0);
  await viewer.close();
  await popup(first).getByRole('button',{name:'Skip'}).click();
  await firstArticle.waitFor({state:'hidden'});
  await marks(second).filter({hasText:'an'}).waitFor({state:'hidden'});
  await first.locator('.cm-content[contenteditable="true"]').waitFor();
  await first.keyboard.press('ArrowLeft');
  await pasteAndUndo('after-proofreading-marker');
  assert.equal(await spelling(first).count(),2);
  assert.equal(await spelling(second).count(),2);
  const third = await mount();
  await third.getByRole('navigation',{name:'File tree'}).getByRole('button',{name:secondaryPath,exact:true}).click();
  await spelling(third).waitFor();
  await third.keyboard.press('End');
  await pasteWritingText(third,'new-tab-marker');
  await third.waitForFunction(() => document.querySelector('.cm-content')?.textContent.endsWith('new-tab-marker'));
  await third.keyboard.press('Control+z');
  await spelling(first).first().click();
  await popup(first).getByRole('button',{name:'Add to dictionary',exact:true}).click();
  await Promise.all([first,second,third].map(page => spelling(page).first().waitFor({state:'detached'})));
  const wordStart = initial.indexOf(word);
  assert.deepEqual(dictionaryRequests,[{path:'main.tex',revision:1,rule:spellingRule,span:{char_start:wordStart,char_end:wordStart+word.length}}]);
  assert.equal(await marks(second).filter({hasText:','}).count(),1);
  await third.close();
  const keyboardButton = second.getByRole('button',{name:'English proofreading'});
  await keyboardButton.focus();
  await second.keyboard.press('Enter');
  const commaSuggestion = suggestion(second,commaMessage);
  await commaSuggestion.focus();
  await second.keyboard.press('Enter');
  await popup(second).getByText(commaMessage,{exact:true}).waitFor({timeout:3000}).catch(async error => {
    throw new Error(`${error.message}\n${JSON.stringify({marks:await marks(second).allTextContents(),popups:await popup(second).allTextContents(),errors},null,2)}`);
  });
  const divider = await second.getByRole('button',{name:'Resize PDF preview'}).boundingBox();
  const coversDivider = await popup(second).evaluate((element, rect) => {
    const surface = element.closest('.cm-tooltip');
    const {left,top} = surface.style;
    const x = rect.x + rect.width / 2;
    const y = rect.y + 80;
    Object.assign(surface.style,{left:`${x-24}px`,top:`${y-16}px`});
    const covers = surface.contains(document.elementFromPoint(x,y));
    Object.assign(surface.style,{left,top});
    return covers;
  }, divider);
  assert.equal(coversDivider,true);
  await popup(second).getByRole('button',{name:/Replace with/}).focus();
  await second.keyboard.press('Escape');
  await popup(second).waitFor({state:'hidden'});
  const comma = marks(second).filter({hasText:','});
  await comma.tap();
  await marks(first).filter({hasText:','}).hover();
  const revisionBeforeCorrection = revision;
  await Promise.all([first,second].map(page => popup(page).getByRole('button',{name:/Replace with/}).click()));
  await first.waitForFunction(() => document.querySelector('.cm-content').textContent.includes('here, there.')).catch(async error => {
    throw new Error(`${error.message}\n${JSON.stringify({
      first: (await first.locator('.cm-content').textContent()).slice(0,120),
      second: (await second.locator('.cm-content').textContent()).slice(0,120),
      saved: savedContent.slice(0,120), revision, sockets: sockets.size, errors
    })}`);
  });
  assert.equal(correctionRequests,2);
  assert.equal(revision,revisionBeforeCorrection+1);
  await comma.waitFor({state:'hidden'});
  await popup(second).waitFor({state:'hidden'});
  await marks(first).filter({hasText:'an'}).waitFor();
  const previousRevision = revision - 1;
  broadcast({type:'proofreading',path:'main.tex',revision:previousRevision,items:[
    ...issue(initial,' ,there',commaRule,'Punctuation','An old response.',[', '])
  ]});
  assert.equal(await marks(first).filter({hasText:','}).count(),0);
  for (const peer of sockets) peer.close();
  await first.locator('.cm-content[contenteditable="true"]').waitFor();
  await marks(first).filter({hasText:'an'}).waitFor();
  assert.equal(checks,2);

  await first.getByRole('button',{name:'English proofreading',exact:true}).click();
  await suggestion(first,articleMessage).click();
  await popup(first).getByText(articleMessage,{exact:true}).waitFor();
  await first.locator('.cm-content').press('Control+Home');
  for (let step=0; step<7; step++) await first.keyboard.press('ArrowRight');
  await first.keyboard.press('Delete');
  await first.keyboard.press('Delete');
  await first.keyboard.insertText('a');
  await marks(first).filter({hasText:'an'}).waitFor({state:'hidden'});
  await popup(first).waitFor({state:'hidden'});
  await marks(second).filter({hasText:'an'}).waitFor({state:'hidden'});
  assert.equal(await first.locator('.cm-content').innerText().then(value => value.startsWith('Source a error.')),true);
  await first.keyboard.press('Control+s');
  await first.waitForFunction(() => document.querySelector('button[title="Version history"]')?.disabled === false);
  assert.equal(compiles,2);

  const docBefore = 'An odd case. Middle here ,there. An end.';
  const injected = new Y.Doc();
  Y.applyUpdate(injected,Y.encodeStateAsUpdate(doc));
  const text = injected.getText('source');
  injected.transact(() => { text.delete(0,text.length); text.insert(0,docBefore); });
  const update = Y.encodeStateAsUpdate(injected,Y.encodeStateVector(doc));
  Y.applyUpdate(doc, update);
  for (const socket of sockets) socket.send(Buffer.from(update));
  await first.waitForFunction(() => document.querySelector('.cm-content').textContent === 'An odd case. Middle here ,there. An end.');
  savedContent = docBefore;
  revision++;
  batch = issue(savedContent,' ,there',commaRule,'Punctuation',commaMessage,[', ']);
  broadcast(saved());
  broadcast(snapshot());
  await marks(first).filter({hasText:','}).waitFor();
  await marks(second).filter({hasText:','}).waitFor();
  const beforeEdits = Y.encodeStateVector(doc);
  injected.transact(() => {
    text.insert(0,'Preface. ');
    text.insert(text.length,' End of the source.');
  });
  const disjoint = Y.encodeStateAsUpdate(injected,beforeEdits);
  Y.applyUpdate(doc, disjoint);
  for (const socket of sockets) socket.send(Buffer.from(disjoint));
  await first.waitForFunction(() => document.querySelector('.cm-content').textContent.startsWith('Preface.'));
  await second.waitForFunction(() => document.querySelector('.cm-content').textContent.endsWith('End of the source.'));
  await marks(first).filter({hasText:','}).waitFor();
  await marks(second).filter({hasText:','}).waitFor();
  const tex = String.raw`\author{Multiple authors

\thanks{Funding (\emph{Joint first author})}

\thanks{Institution one}

\thanks{Institution two}
123% } ignored
\{\} escaped

}
}
End`;
  const texEditor = first.locator('.cm-content');
  await texEditor.press('Control+End');
  await texEditor.press('Control+a');
  await first.keyboard.insertText(tex);
  const closingBraces = texEditor.locator('.cm-line').filter({hasText:/^}$/});
  await closingBraces.last().waitFor();
  const braceStyles = await closingBraces.evaluateAll(lines => lines.map(line => {
    const walker = document.createTreeWalker(line, NodeFilter.SHOW_TEXT);
    return getComputedStyle(walker.nextNode().parentElement).color;
  }));
  assert.equal(await closingBraces.count(),2);
  assert.notEqual(braceStyles[0],braceStyles[1]);
  const [red, green, blue] = braceStyles[1].match(/\d+/g).map(Number);
  assert.ok(red > green * 2 && red > blue * 2);
  const checkTheme = async dark => {
    await first.evaluate(value => document.documentElement.classList.toggle('dark', value), dark);
    await first.waitForFunction(value => {
      const editor = document.querySelector('.cm-content');
      const luminance = css => {
        const [r,g,b] = css.match(/\d+/g).slice(0,3).map(Number).map(v => v / 255)
          .map(v => v <= .04045 ? v / 12.92 : ((v + .055) / 1.055) ** 2.4);
        return r * .2126 + g * .7152 + b * .0722;
      };
      const background = luminance(getComputedStyle(editor.closest('.cm-scroller')).backgroundColor);
      const command = editor.querySelector('.cm-line span');
      return command && (background < .5) === value && [editor,command].every(node => {
        const text = luminance(getComputedStyle(node).color);
        return (Math.max(text, background) + .05) / (Math.min(text, background) + .05) >= 4.5;
      });
    }, dark);
  };
  const originalDraft = await texEditor.innerText();
  await checkTheme(true);
  await checkTheme(false);
  assert.equal(await texEditor.innerText(), originalDraft);
  const literalBraceLines = texEditor.locator('.cm-line').filter({hasText:/ignored|escaped/});
  for (const line of await literalBraceLines.all()) {
    const color = await line.evaluate(element => {
      const walker = document.createTreeWalker(element, NodeFilter.SHOW_TEXT);
      for (let text; (text = walker.nextNode());) {
        if (text.textContent.includes('}')) return getComputedStyle(text.parentElement).color;
      }
    });
    assert.notEqual(color,braceStyles[1]);
  }

  for (const denied of [false,true]) {
    const gate = Promise.withResolvers();
    const waiting = await mount(true,gate.promise);
    const waitingEditor = waiting.locator('.cm-content');
    const discard = 'discard-pending-paste';
    await waitingEditor.click({position:{x:32,y:14}});
    await pasteWritingText(waiting,discard);
    if (denied) {
      gate.resolve(4403);
      await waiting.getByText('Collaboration access is unavailable',{exact:true}).waitFor();
      assert.ok((await waitingEditor.textContent()).includes(discard) === false);
    }
    await waiting.getByRole('navigation',{name:'File tree'}).getByRole('button',{name:secondaryPath,exact:true}).click();
    await waiting.locator('.cm-content[contenteditable="true"]').waitFor();
    if (!denied) gate.resolve();
    assert.equal(await waitingEditor.textContent(),secondarySource);
    if (!denied) {
      await waiting.getByRole('navigation',{name:'File tree'}).getByRole('button',{name:'main.tex',exact:true}).click();
      await waiting.locator('.cm-content[contenteditable="true"]').waitFor();
      assert.ok((await waitingEditor.textContent()).includes(discard) === false);
    }
    await waiting.close();
  }
  assert.deepEqual(errors,[]);
  console.log('PASS: nonblocking compilation, collaborative clipboard paste, exact spans, hover/tap/keyboard and light/dark glass, read-only access, project dictionary across files and collaborators, cross-tab skip and correction, reconnect, remote edits, and TeX group highlighting');
} finally {
  await browser.close();
  doc.destroy();
  secondaryDoc.destroy();
}
