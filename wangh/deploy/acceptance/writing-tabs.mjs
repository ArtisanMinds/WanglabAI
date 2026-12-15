import assert from 'node:assert/strict';
import fs from 'node:fs';
import JSZip from 'jszip';
import * as Y from 'yjs';
import { launchChromium } from './chromium.mjs';
import { mountWritingFixture as mount, pasteWritingText } from './writing-fixture.mjs';

const browser = await launchChromium();
try {
  const page = await browser.newPage({viewport: {width: 1400, height: 900}, acceptDownloads:true});
  page.setDefaultTimeout(8000);
  const errors = [];
  page.on('pageerror', error => errors.push(error.message));
  const project = {id:'paper', title:'Test project', owner_id:'owner', group_id:null, editable:true, size_bytes:124, updated_at:1, members:[], entry:'main.tex', annotation_counts:{},
    files:[{path:'main.tex',content:'Alpha beta gamma',revision:1},{path:'refs.bib',content:'Bibliography',revision:1},
      {path:'figures/notes/metadata.txt',content:null,revision:1,size_bytes:28}],
    figures:[{path:'figures/plot.png',revision:1,size_bytes:68}]};
  const incoming = {...project,id:'accepted-project',title:'Accepted project',owner_id:'alice',owner_name:'Alice',shared:true,editable:true};
  const invitation = (id, projectId, title) => ({id,project_id:projectId,project_title:title,owner_id:'alice',owner_name:'Alice',group_id:null,expires_at:null});
  let invitations = [invitation('accept-me',incoming.id,incoming.title),invitation('reject-me','rejected-project','Rejected project')];
  let invitationRequests = 0;
  const candidates = Array.from({length:33}, (_, index) => {
    const number = String(index + 1).padStart(2, '0');
    return {user_id:`member-${number}`,name:`Member ${number}`,email:`member${number}@lab.invalid`};
  });
  let memberSelection = [{...candidates[31],status:'pending',permission:'edit'},{...candidates[32],status:'accepted',permission:'read'}];
  const longCollaborator = '欧阳司马诸葛上官东方独孤南宫慕容皇甫公孙轩辕令狐';
  const sharedListProject = {...project, id:'shared-list-project', title:'List of collaborators', owner_name:'Project owner', shared:true,
    shared_with:[{user_id:'long',name:longCollaborator},{user_id:'second',name:'Blue Nguyen'},{user_id:'third',name:'Cleo Williams'}]};
  const widthTestNames = ['王雨涵','Alex Smith','Cleo Williams','刘昊','林晓彤'];
  const widthTestProject = {...sharedListProject,id:'sharing-width',title:'Collaborator widths',
    shared_with:widthTestNames.map((name,index) => ({name,user_id:`width-${index}`}))};
  const noCollaboratorProject = {...project,id:'no-collaborators',title:'No collaborator project',owner_id:'alice',group_id:'lab',editable:false,shared_with:[],
    figures:[{path:'attachment.pdf',revision:1,size_bytes:14}]};
  const memberRequests = [];
  const globalDirectoryRequests = [];
  const image = Buffer.from('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+qmioAAAAASUVORK5CYII=', 'base64');
  const metadataContent = 'Measurement notes in UTF-8.\nSecond source line.\nLast source line.\n';
  const sourceReads = [];
  const sourceDownloads = [];
  const dictionaries = {[project.id]:['neurophotonics','quasifibril'],[noCollaboratorProject.id]:['plasmonics']};
  const dictionaryMutations = [];
  let figureRequests = 0;
  const calls = [];
  const uploadedSources = [];
  const conversationRequests = [];
  const pdfRequests = [];
  const viewerWrites = [];
  let syncMapExpired = false, holdSyncCompile;
  const trashRequests = [];
  let storageRequests = 0;
  const fixturePDF = '%PDF-1.4\n%%EOF';
  const viewerPDF = '%PDF-1.4\n% Updated source saved by the owner\n%%EOF';
  const sharedPDF = '%PDF-1.4\n% Shared preview from the owner\n%%EOF';
  const updatedSharedPDF = '%PDF-1.4\n% Updated shared preview from another collaborator\n%%EOF';
  const longHistoryPath = `drafts/${'longfilename'.repeat(12)}.tex`;
  const longHistoryLine = 'longword'.repeat(75);
  const historyFiles = [
    {path:'main.tex',previous_path:null,binary:false,directory:false,restore_path:'main.tex',revision:2},
    {path:'refs.bib',previous_path:null,binary:false,directory:false,restore_path:'refs.bib',revision:2},
    {path:longHistoryPath,previous_path:null,binary:false,directory:false,restore_path:longHistoryPath,revision:2}
  ];
  const edit = {id:'12',action:'edit',created_at:Date.parse('2026-11-21T21:30:00Z') / 1000,
    actors:[{id:'owner',name:'Owner'},{id:'peer',name:'Peer'}],files:historyFiles};
  const rename = {id:'7',action:'project_renamed',created_at:Date.parse('2026-11-21T05:00:00Z') / 1000,
    actors:[{id:'owner',name:'Owner'}],files:[],context:{previous_title:'Working title',title:project.title}};
  const historyCursor = 'older-project-changes';
  const historyLists = [], historyDetails = [];
  const changeText = new Map([['main.tex',['Previous result.','Current result.']],['refs.bib',['Old citation.','Corrected citation.']],
    [longHistoryPath,['Previous draft.',longHistoryLine]]]);
  let incomingServerSnapshot = incoming;
  const pdfHeaders = key => ({'X-Preview-Key':key,'X-Compile-Log':key});
  const previewKey = (id, form) => [id, form.entry, JSON.stringify(form.revisions)].join(':');
  const snapshot = item => ({entry:item.entry,revisions:Object.fromEntries([...item.files,...item.figures].map(({path,revision}) => [path,revision]))});
  const previews = new Map([[previewKey(incoming.id, snapshot(incoming)), 'b'.repeat(64)]]);
  let releaseFirstCompile, releaseFirstLog;
  const waitingForFirstCompile = new Promise(resolve => { releaseFirstCompile = resolve; });
  const waitingForFirstLog = new Promise(resolve => { releaseFirstLog = resolve; });
  let logRequests = 0;
  let trashed = false;
  let annotations = [];
  let pickerCount = 0, popupCount = 0;
  page.on('filechooser', () => pickerCount++);
  page.on('popup', () => popupCount++);
  let presenceSocket;
  let viewerRemoved = false;
  let projectListUnavailable = false;
  const broadcastPresence = (position = null) => {
    presenceSocket.send(JSON.stringify({type:'presence',peers:[
      {id:'owner',name:'Owner',color:0,position:null},
      {id:'peer',name:'Peer',color:1,position}
    ]}));
  };
  await page.routeWebSocket(/\/presence$/, socket => socket.onMessage(() => {
    presenceSocket = socket;
    broadcastPresence();
  }));
  let viewerCollaborationConnections = 0;
  await page.routeWebSocket(/\/no-collaborators\/collaboration\?/, () => viewerCollaborationConnections++);
  let collaborationConnections = 0;
  await page.routeWebSocket(/\/accepted-project\/collaboration\?/, socket => {
    collaborationConnections++;
    socket.onMessage(message => {
      if (typeof message !== 'string') return;
      const file = incoming.files[0];
      const doc = new Y.Doc();
      doc.getText('source').insert(0,file.content);
      socket.send(JSON.stringify({type:'ready',epoch:'fixture',content:file.content,revision:file.revision,updated_at:1,size_bytes:60}));
      socket.send(Buffer.from(Y.encodeStateAsUpdate(doc)));
      doc.destroy();
    });
  });
  await page.route('https://writing.invalid/**', async route => {
    const {pathname,searchParams} = new URL(route.request().url());
    if (pathname.includes(`/projects/${noCollaboratorProject.id}`) && route.request().method() !== 'GET' &&
        !/\/tools\/(?:compile|preview|synctex\/(?:pdf|source))$/.test(pathname)) {
      viewerWrites.push([route.request().method(),pathname]);
      return route.fulfill({status:403,json:{detail:'You have read-only access to this project'}});
    }
    if (pathname === '/') return route.fulfill({contentType:'text/html',body:'<!doctype html><body></body>'});
    if (pathname === '/api/storage') {
      storageRequests++;
      return route.fulfill({json:{quota_bytes:1000,quota_used_bytes:400,available_bytes:600,
        library_bytes:50,library_counted:true,writing_bytes:120,other_bytes:230}});
    }
    if (['/api/users/search','/api/users/lookup','/api/groups'].includes(pathname)) globalDirectoryRequests.push(pathname);
    if (pathname.endsWith('/invitations')) {
      invitationRequests++;
      return route.fulfill({json:{items:invitations}});
    }
    if (pathname.endsWith('/invitations/reject-me/reject') || pathname.endsWith('/invitations/accept-me/accept')) {
      const [, id, action] = pathname.split('/').slice(-3);
      const { project_id } = invitations.find(invitation => invitation.id === id);
      invitations = invitations.filter(invitation => invitation.id !== id);
      calls.push([action,id]);
      return route.fulfill({json:{project_id,status:action === 'accept' ? 'accepted' : 'rejected'}});
    }
    if (pathname.endsWith('/projects')) {
      if (projectListUnavailable) return route.fulfill({status:503,json:{detail:'Writing project list unavailable'}});
      const trash = searchParams.get('trashed') === 'true';
      if (trash) trashRequests.push('list');
      const collaborators = memberSelection.filter(member => member.status === 'accepted').map(({user_id,name}) => ({user_id,name}));
      project.shared_with = collaborators;
      const items = trash ? (trashed ? [{...project,deleted_at:2}] : []) :
        (trashed ? [] : [project,sharedListProject,widthTestProject,noCollaboratorProject]);
      return route.fulfill({json:{items,limits:{upload_bytes:1000,edit_bytes:1000}}});
    }
    if (pathname.endsWith('/paper')) {
      if (route.request().method() === 'DELETE') {
        trashed = true;
        trashRequests.push('delete');
        return route.fulfill({json:{deleted:true}});
      }
      return route.fulfill({json:project});
    }
    if (pathname.endsWith('/paper/restore')) {
      trashed = false;
      trashRequests.push('restore');
      return route.fulfill({json:{restored:true}});
    }
    if (pathname.endsWith('/accepted-project')) {
      return invitations.some(invitation => invitation.project_id === incoming.id)
        ? route.fulfill({status:404,json:{detail:'Writing project not found'}})
        : route.fulfill({json:incomingServerSnapshot});
    }
    if (pathname.endsWith('/no-collaborators')) return viewerRemoved
      ? route.fulfill({status:404,json:{detail:'Writing project not found'}})
      : route.fulfill({json:noCollaboratorProject});
    const changeRoute = pathname.match(/^\/api\/v1\/library\/tex\/projects\/paper\/changes(?:\/([^/]+))?$/);
    if (changeRoute) {
      assert.equal(route.request().method(), 'GET');
      const changeId = changeRoute[1];
      if (!changeId) {
        const cursor = searchParams.get('cursor');
        historyLists.push(cursor);
        if (cursor === null) return route.fulfill({json:{items:[edit],next_cursor:historyCursor}});
        assert.equal(cursor, historyCursor);
        return route.fulfill({json:{items:[rename],next_cursor:null}});
      }
      const requestedPath = searchParams.get('path');
      historyDetails.push([changeId,requestedPath]);
      if (changeId === rename.id) return route.fulfill({json:{...rename,selected:null}});
      assert.equal(changeId, edit.id);
      const path = requestedPath ?? historyFiles[0].path;
      const [before, after] = changeText.get(path);
      const diff = [`--- ${path}`,`+++ ${path}`,'@@ -1 +1 @@',`-${before}`,`+${after}`];
      return route.fulfill({json:{...edit,selected:{...historyFiles.find(file => file.path === path),before,after,diff,too_large:false}}});
    }
    if (pathname.endsWith('/figures')) {
      figureRequests++;
      return searchParams.get('path') === 'attachment.pdf'
        ? route.fulfill({contentType:'application/pdf',body:fixturePDF})
        : route.fulfill({contentType:'image/png',body:image});
    }
    if (/\/tools\/(?:preview|compile)$/.test(pathname)) {
      const [id,,action] = pathname.split('/').slice(-3);
      if (invitations.some(invitation => invitation.project_id === id))
        return route.fulfill({status:404,json:{detail:'Writing project not found'}});
      if (route.request().method() === 'GET') return route.fulfill({json:{queued:false}});
      const form = route.request().postDataJSON();
      const item = id === incoming.id ? incomingServerSnapshot : id === noCollaboratorProject.id ? noCollaboratorProject : project;
      const digest = previewKey(id, {entry:form.entry,revisions:snapshot(item).revisions});
      let key = previews.get(digest);
      const rebuildMapping = action === 'compile' && syncMapExpired;
      pdfRequests.push({id,action,form,hit:!!key});
      if (action === 'compile') {
        calls.push(['compile',form]);
        if (id === project.id && previews.size === 1 && !key) await waitingForFirstCompile;
        if (!key) previews.set(digest, key = String(previews.size).padStart(64,'0'));
        if (holdSyncCompile) await holdSyncCompile;
        syncMapExpired = false;
      }
      if (!key || (action === 'compile' && key === form.preview_key && !rebuildMapping)) return route.fulfill({status:204});
      let body = fixturePDF;
      if (id === incoming.id) body = incomingServerSnapshot === incoming ? sharedPDF : updatedSharedPDF;
      if (item === noCollaboratorProject && item.files[0].revision > 1) body = viewerPDF;
      return route.fulfill({contentType:'application/pdf',body,headers:pdfHeaders(key)});
    }
    if (/\/compilation-logs\/[a-f0-9]{64}$/.test(pathname)) {
      const first = ++logRequests === 1;
      if (first) await waitingForFirstLog;
      const message = first ? 'Stale compile error' : 'Undefined control sequence.';
      return route.fulfill({contentType:'text/plain',body:`This is XeTeX\nLaTeX Warning: Reference undefined on input line 1.\n\n./main.tex:1: ${message}\nl.1 \\wrong\n\n\n`});
    }
    if (pathname.endsWith('/tools/synctex/pdf')) {
      pdfRequests.push({action:'locate-pdf',form:route.request().postDataJSON()});
      if (syncMapExpired) return route.fulfill({status:409,json:{detail:'Compile to update source and PDF positions'}});
      return route.fulfill({json:{position:{page:1,x:12,y:34,left:8,bottom:36,width:22,height:10}}});
    }
    if (pathname.endsWith('/tools/synctex/source')) {
      pdfRequests.push({action:'locate-source',form:route.request().postDataJSON()});
      if (syncMapExpired) return route.fulfill({status:409,json:{detail:'Compile to update source and PDF positions'}});
      const item = pathname.includes(`/projects/${noCollaboratorProject.id}/`) ? noCollaboratorProject : project;
      return route.fulfill({json:{position:{path:'main.tex',line:1,revision:item.files.find(file => file.path === 'main.tex').revision}}});
    }
    if (pathname.endsWith('/tools/lint')) return route.fulfill({json:{items:[]}});
    const dictionaryRoute = /\/([^/]+)\/tools\/dictionaries\/project$/.exec(pathname);
    if (dictionaryRoute) {
      const id = dictionaryRoute[1], editable = id === project.id;
      const method = route.request().method();
      if (method !== 'GET') {
        assert.equal(editable,true);
        const {word} = route.request().postDataJSON();
        dictionaryMutations.push({id,method,word});
        dictionaries[id] = method === 'POST' ? [...dictionaries[id],word] : dictionaries[id].filter(item => item !== word);
      }
      return route.fulfill({json:{words:dictionaries[id] ?? [],editable}});
    }
    if (pathname.endsWith('/files') && route.request().method() === 'GET' && searchParams.get('path') === 'figures/notes/metadata.txt') {
      const path = searchParams.get('path');
      sourceReads.push(path);
      return route.fulfill({json:{path,revision:1,content:metadataContent,size_bytes:Buffer.byteLength(metadataContent)}});
    }
    if (pathname.endsWith('/source.zip')) {
      const path = searchParams.get('path');
      sourceDownloads.push({pathname,path});
      const archive = new JSZip();
      if (path === 'figures') {
        archive.file('figures/plot.png',image);
        archive.file('figures/notes/metadata.txt',metadataContent);
      } else if (path === 'reader-directory') archive.folder('reader-directory');
      else assert.fail(`Unexpected archive download: ${path}`);
      return route.fulfill({contentType:'application/zip',body:await archive.generateAsync({type:'nodebuffer'})});
    }
    if (pathname.endsWith('/paper/files/upload') && route.request().method() === 'PUT') {
      const request = route.request();
      const form = await new Response(request.postDataBuffer(), {
        headers: {'Content-Type':request.headers()['content-type']},
      }).formData();
      const file = form.get('file');
      const path = form.get('path');
      const revision = Number(form.get('revision'));
      const content = await file.text();
      uploadedSources.push({path,name:file.name,content,revision});
      const updated = {path,content,size_bytes:file.size,revision:revision+1};
      project.files = [...project.files.filter(file => file.path !== path),updated];
      project.size_bytes += file.size;
      return route.fulfill({json:{file:updated,updated_at:2,size_bytes:project.size_bytes}});
    }
    if (pathname.endsWith('/files') && route.request().method() === 'PUT') {
      const saved = route.request().postDataJSON(); calls.push(['save',saved]);
      const updated = {...saved,revision:saved.revision+1};
      project.files = [...project.files.filter(file => file.path !== saved.path),updated];
      return route.fulfill({json:{path:saved.path,revision:saved.revision+1,updated_at:2,size_bytes:90}});
    }
    if (pathname === `/api/v1/library/tex/projects/${project.id}/conversation` && route.request().method() === 'POST') {
      const form = route.request().postDataJSON();
      conversationRequests.push(form);
      return route.fulfill({json:{chat_id:'draft-writing',model_id:form.model_id,folder_id:'library'}});
    }
    if (pathname.endsWith('/annotations')) {
      if (route.request().method() === 'GET') {
        const file = searchParams.get('path');
        return route.fulfill({json:{items:annotations.filter(note => !file || file === note.path)}});
      }
      const data = route.request().postDataJSON();
      calls.push(['annotation', data]);
      const item = {...data, id:'note', user_id:'owner', user_name:'Owner', quote:'Alpha beta gamma AB', created_at:1};
      annotations.push(item);
      project.annotation_counts[data.path] = annotations.filter(note => note.path === data.path).length;
      return route.fulfill({json:item});
    }
    if (pathname.endsWith('/annotations/note') && route.request().method() === 'DELETE') {
      delete project.annotation_counts[annotations[0].path];
      annotations = [];
      return route.fulfill({json:{deleted:true}});
    }
    if (pathname.endsWith('/sharing')) {
      if (route.request().method() === 'PUT') {
        const body = route.request().postDataJSON();
        calls.push(['share',body]);
        memberSelection = body.user_ids.map(id => ({
          ...(memberSelection.find(member => member.user_id === id) ?? {...candidates.find(member => member.user_id === id),status:'pending'}),
          permission:body.viewer_ids.includes(id) ? 'read' : 'edit'
        }));
        return route.fulfill({json:{members:body.user_ids}});
      }
      const query = searchParams.get('query');
      const limit = Number(searchParams.get('limit'));
      const offset = Number(searchParams.get('offset'));
      memberRequests.push({query,limit,offset});
      const matched = candidates.filter(member => member.name.toLowerCase().includes(query.toLowerCase()) || member.email.includes(query.toLowerCase()));
      return route.fulfill({json:{members:memberSelection.map(member => member.user_id),selected:memberSelection,candidates:matched.slice(offset,offset + limit),total:matched.length}});
    }
    if (pathname.endsWith('/group')) {
      calls.push(['move',route.request().postDataJSON()]);
      return route.fulfill({json:{id:project.id,group_id:'lab'}});
    }
    return route.fulfill({status:404});
  });
  await page.goto('https://writing.invalid/');
  await mount(page);
  assert.deepEqual(errors, []);
  const writingDot = page.getByRole('img',{name:'Writing invitations'});
  await writingDot.waitFor();
  assert.match(await writingDot.getAttribute('class'),/\bbg-blue-500\b/);
  const storage = page.getByRole('region',{name:'Workspace storage'});
  await storage.getByText('400 used').waitFor();
  assert.equal(await page.getByRole('button',{name:'Trash',exact:true}).count(),1);
  const projectTable = page.getByRole('table');
  const projectButton = title => projectTable.getByRole('button',{name:title,exact:true});
  const sharedRow = projectTable.getByRole('row').filter({hasText:'List of collaborators'});
  const showCollaborators = sharedRow.getByRole('button',{name:'Show collaborators'}).filter({visible:true});
  const collaboratorPopup = page.getByRole('dialog',{name:'Collaborators'});
  await showCollaborators.waitFor();
  assert.equal(await showCollaborators.innerText(),`${longCollaborator}\n+2`);
  assert.equal(await sharedRow.getByText('Project owner',{exact:true}).filter({visible:true}).count(),1);
  const rowWithName = title => projectTable.getByRole('row').filter({has:page.getByRole('button',{name:title,exact:true})});
  const visibleCollaborators = row => row.getByRole('button',{name:'Show collaborators'}).filter({visible:true});
  const widthsRow = rowWithName(widthTestProject.title);
  const widthsTrigger = visibleCollaborators(widthsRow);
  const projectNameStyle = element => element.evaluate(node => {
    const {fontFamily,fontSize,fontWeight,lineHeight,color} = getComputedStyle(node);
    return [fontFamily,fontSize,fontWeight,lineHeight,color];
  });
  const bodyStyle = await projectNameStyle(projectButton(widthTestProject.title));
  assert.deepEqual(await projectNameStyle(widthsRow.getByText('Project owner',{exact:true}).filter({visible:true})),bodyStyle);
  assert.deepEqual(await projectNameStyle(widthsTrigger.locator('span').first()),bodyStyle);
  assert.equal(await visibleCollaborators(rowWithName(project.title)).innerText(),'Member 33');
  const emptyRow = rowWithName(noCollaboratorProject.title);
  assert.equal(await visibleCollaborators(emptyRow).count(),0);
  await emptyRow.getByText('No collaborators',{exact:true}).filter({visible:true}).waitFor();

  const sharingResize = page.locator('[data-resize-column="sharing"]');
  const [handle, column] = await Promise.all([sharingResize.boundingBox(), sharingResize.locator('xpath=..').boundingBox()]);
  const start = handle.x + handle.width / 2;
  const y = handle.y + handle.height / 2;
  const dragTo = (size) => page.mouse.move(start + size - column.width, y);
  const waitForNames = (expected) => page.waitForFunction(text =>
    [...document.querySelectorAll('button[aria-label="Show collaborators"]')].some(node => node.clientWidth && node.innerText === text),expected);
  await page.mouse.move(start,y);
  await page.mouse.down();
  await dragTo(102);
  await waitForNames('王雨涵\n+4');
  assert.equal(await showCollaborators.locator('span').first().evaluate(node =>
    node.scrollWidth > node.clientWidth && getComputedStyle(node).textOverflow === 'ellipsis'),true);
  await dragTo(185);
  await waitForNames('王雨涵, Alex Smith\n+3');
  await dragTo(470);
  await waitForNames('王雨涵, Alex Smith, Cleo Williams\n+2');
  await page.mouse.up();
  await widthsTrigger.hover();
  const hoverList = page.getByRole('tooltip').filter({hasText:widthTestNames[0]});
  await hoverList.waitFor();
  assert.deepEqual(await hoverList.getByRole('listitem').allTextContents(),widthTestNames);
  await page.mouse.move(0,0);
  await hoverList.waitFor({state:'hidden'});

  await sharedRow.getByRole('button',{name:'Rename project'}).focus();
  await page.keyboard.press('Tab');
  assert.equal(await showCollaborators.evaluate(button => document.activeElement === button),true);
  await page.keyboard.press('Enter');
  await collaboratorPopup.waitFor();
  assert.deepEqual(await collaboratorPopup.getByRole('listitem').allTextContents(),[longCollaborator,'Blue Nguyen','Cleo Williams']);
  await page.waitForFunction(() => document.activeElement?.matches('[data-popover-content]'));
  await page.keyboard.press('Escape');
  await collaboratorPopup.waitFor({state:'hidden'});
  await page.waitForFunction(() => document.activeElement?.getAttribute('aria-label') === 'Show collaborators');
  await page.setViewportSize({width:390,height:844});
  await page.evaluate(() => window.writingCompact.set(true));
  const compactCollaborators = projectButton('List of collaborators').locator('xpath=ancestor::td')
    .getByRole('button',{name:'Show collaborators'});
  await compactCollaborators.click();
  await collaboratorPopup.waitFor();
  const bounds = await collaboratorPopup.boundingBox();
  assert.ok(bounds.x >= 0 && bounds.x + bounds.width <= 390);
  assert.deepEqual(await collaboratorPopup.getByRole('listitem').allTextContents(),[longCollaborator,'Blue Nguyen','Cleo Williams']);
  await page.waitForFunction(() => document.activeElement?.matches('[data-popover-content]'));
  await page.keyboard.press('Escape');
  await collaboratorPopup.waitFor({state:'hidden'});
  await page.setViewportSize({width:1400,height:900});
  await page.evaluate(() => window.writingCompact.set(false));
  const actions = projectTable.getByRole('button',{name:`Project actions for ${project.title}`});
  await actions.hover();
  await page.getByRole('tooltip').filter({hasText:'More'}).waitFor();
  await storage.getByText('400 used').waitFor();
  const storageRequestsBeforeEdit = storageRequests;
  const [firstPreview] = await Promise.all([
    page.waitForResponse(response => response.url().endsWith('/paper/tools/preview')),
    projectButton(project.title).click()
  ]);
  const editor = page.locator('.cm-content');
  const tabs = page.getByRole('group',{name:'Open files'});
  const tree = page.getByRole('navigation',{name:'File tree'});
  const refreshTree = tree.getByRole('button',{name:'Refresh',exact:true});
  const projectMore = page.locator('[data-writing-project-context]').getByRole('button',{name:/Project actions for/});
  const dictionaryDialog = page.getByRole('dialog',{name:'Dictionary',exact:true});
  const dictionaryWords = dictionaryDialog.getByRole('listitem');
  async function openDictionary() {
    await projectMore.click();
    await page.getByRole('menuitem',{name:'Dictionary',exact:true}).click();
  }
  const treeMenu = page.getByRole('menu');
  const openFileMenu = async name => {
    await tree.getByRole('button',{name:`File actions for ${name}`,exact:true}).click();
    await treeMenu.waitFor();
  };
  const fileMenuLabels = async () => (await treeMenu.getByRole('menuitem').allTextContents()).map(label => label.trim());
  const menuDownload = async name => {
    const [download] = await Promise.all([
      page.waitForEvent('download'), treeMenu.getByRole('menuitem',{name:'Download',exact:true}).click()
    ]);
    assert.equal(download.suggestedFilename(),name);
    await treeMenu.waitFor({state:'hidden'});
    return fs.readFileSync(await download.path());
  };
  const sort = tree.getByRole('button',{name:'Sort files descending'});
  const treePaths = () => tree.locator('button[title="main.tex"], button[title="refs.bib"]')
    .evaluateAll(buttons => buttons.map(button => button.title));
  await sort.waitFor();
  assert.equal(await page.getByRole('button',{name:'Trash',exact:true}).count(),1);
  assert.equal(storageRequests,storageRequestsBeforeEdit);
  const storageDetails = page.getByRole('tooltip').filter({hasText:'Current project'});
  await storage.hover();
  assert.equal(await storageDetails.getByText('Current project').locator('..').innerText(),'Current project\n124');
  await tree.getByRole('button',{name:'figures',exact:true}).click();
  await storage.hover();
  assert.equal(await storageDetails.getByText('Current folder').locator('..').innerText(),'Current folder\n96');
  assert.equal(storageRequests,storageRequestsBeforeEdit);
  await tree.getByRole('button',{name:'figures',exact:true}).click();
  assert.deepEqual(await treePaths(), ['main.tex','refs.bib']);
  await sort.click();
  assert.deepEqual(await treePaths(), ['refs.bib','main.tex']);
  assert.equal(await sort.getAttribute('aria-pressed'),'true');
  assert.equal(await page.getByRole('menu').count(),0);
  await sort.click();
  assert.deepEqual(await treePaths(), ['main.tex','refs.bib']);
  await tree.getByRole('button',{name:'figures',exact:true}).click();
  await tree.getByRole('button',{name:'notes',exact:true}).click();
  await openFileMenu('metadata.txt');
  assert.equal((await menuDownload('metadata.txt')).toString(),metadataContent);
  assert.deepEqual(sourceReads,['figures/notes/metadata.txt']);
  assert.equal(await tabs.getByRole('button',{name:'figures/notes/metadata.txt',exact:true}).count(),0);
  await openFileMenu('figures');
  assert.deepEqual(await fileMenuLabels(),['Download','Rename','Delete']);
  const folderDownload = await JSZip.loadAsync(await menuDownload('figures.zip'));
  assert.deepEqual(await folderDownload.file('figures/plot.png').async('nodebuffer'),image);
  assert.equal(await folderDownload.file('figures/notes/metadata.txt').async('string'),metadataContent);
  assert.deepEqual(sourceDownloads,[{pathname:'/api/v1/library/tex/projects/paper/source.zip',path:'figures'}]);
  await tree.getByRole('button',{name:'figures',exact:true}).click();
  const pdf = page.locator('[data-test-pdf-url]');
  const downloadPDF = async title => {
    const [download] = await Promise.all([
      page.waitForEvent('download'), page.getByRole('button',{name:'Download PDF',exact:true}).click()
    ]);
    assert.equal(download.suggestedFilename(), `${title}.pdf`);
    return fs.readFileSync(await download.path(), 'utf8');
  };
  const previewBytes = () => pdf.evaluate(async element => (await fetch(element.dataset.testPdfUrl)).text());
  const back = page.getByRole('button',{name:'Back to writing projects',exact:true});
  const backLabel = back.getByText('Back to writing projects',{exact:true});
  const projectHeading = page.getByRole('heading',{name:project.title,exact:true,level:1});
  const projectListHeading = page.getByRole('heading',{name:'All projects',exact:true,level:1});
  async function verifyBackLayout(viewportWidth) {
    await backLabel.waitFor();
    const [button, label, heading] = await Promise.all([
      back.boundingBox(), backLabel.boundingBox(), projectHeading.boundingBox()
    ]);
    assert.ok(button && label && heading);
    assert.ok(button.x >= 0 && button.x + button.width <= heading.x);
    assert.ok(heading.x + heading.width <= viewportWidth);
    assert.ok(label.x >= button.x && label.x + label.width <= button.x + button.width);
  }
  await verifyBackLayout(1400);
  const openFromList = title => projectButton(title).click();
  const history = page.getByRole('button',{name:'Version history',exact:true});
  const waitForCompile = () => page.waitForFunction(() => document.querySelector('button[title="Download PDF"]')?.disabled === false);
  await openDictionary();
  await dictionaryWords.getByText('neurophotonics',{exact:true}).waitFor();
  assert.equal(await dictionaryDialog.getByRole('button',{name:'Research group dictionary',exact:true}).count(),0);
  await dictionaryDialog.getByRole('searchbox',{name:'Search words'}).fill('QUAS');
  assert.deepEqual(await dictionaryWords.locator('span').allTextContents(),['quasifibril']);
  await dictionaryDialog.getByRole('searchbox',{name:'Search words'}).fill('absent');
  await dictionaryDialog.getByText('No matching words',{exact:true}).waitFor();
  await dictionaryDialog.getByRole('searchbox',{name:'Search words'}).clear();
  const wordInput = dictionaryDialog.getByRole('textbox',{name:'New word'});
  await wordInput.fill('  photoisomer  ');
  const [lintRefresh] = await Promise.all([
    page.waitForRequest(request => request.method() === 'GET' && new URL(request.url()).pathname.endsWith('/tools/lint')),
    dictionaryDialog.getByRole('button',{name:'Add',exact:true}).click()
  ]);
  assert.equal(new URL(lintRefresh.url()).searchParams.get('path'),'main.tex');
  await dictionaryWords.getByText('photoisomer',{exact:true}).waitFor();
  await dictionaryDialog.getByRole('button',{name:'Delete photoisomer',exact:true}).click();
  await dictionaryWords.getByText('photoisomer',{exact:true}).waitFor({state:'hidden'});
  await dictionaryDialog.getByRole('button',{name:'Close',exact:true}).click();
  await dictionaryDialog.waitFor({state:'hidden'});
  assert.equal(firstPreview.status(),204);
  assert.equal(await pdf.count(), 0);
  assert.equal(await page.getByRole('button',{name:'Reload project',exact:true}).count(),0);
  const pasteAndUndo = async text => {
    await pasteWritingText(page,text);
    await page.waitForFunction(value => document.querySelector('.cm-content')?.textContent.includes(value), text);
    await page.keyboard.press('Control+z');
    assert.equal(await editor.innerText(),'Alpha beta gamma');
  };
  await editor.click({position:{x:40,y:15}});
  await pasteAndUndo('first-paste-marker');
  const firstCompile = page.waitForRequest(request => request.url().endsWith('/paper/tools/compile'));
  const firstDownload = downloadPDF(project.title);
  await firstCompile;
  assert.equal(await editor.getAttribute('contenteditable'),'true');
  await editor.click({position:{x:40,y:15}});
  await pasteAndUndo('compile-paste-marker');
  releaseFirstCompile();
  assert.equal(await firstDownload,fixturePDF);
  assert.equal(await page.getByRole('button',{name:'Add to bookshelf',exact:true}).count(),0);
  await pdf.waitFor({state:'attached',timeout:5000}).catch(async error => {
    throw new Error(`${error.message}\n${await page.locator('body').innerText()}\n${errors.join('\n')}`);
  });
  await history.waitFor();
  await waitForCompile();
  const cachedKey = await pdf.getAttribute('data-test-pdf-key');
  const activeRequests = () => pdfRequests.filter(request => ['preview','compile'].includes(request.action));
  assert.deepEqual(activeRequests().map(({action,hit}) => [action,hit]),[['preview',false],['compile',false]]);
  assert.deepEqual(activeRequests()[1].form, {...snapshot(project),preview_key:null});
  assert.equal(await downloadPDF(project.title),fixturePDF);
  assert.equal(activeRequests().length, 2);
  await page.setViewportSize({width:390,height:844});
  await page.evaluate(() => window.writingCompact.set(true));
  await verifyBackLayout(390);
  await back.click();
  await projectListHeading.waitFor();
  await projectButton(project.title).waitFor();
  await back.waitFor({state:'detached'});
  await page.setViewportSize({width:1400,height:900});
  await page.evaluate(() => window.writingCompact.set(false));
  await openFromList(project.title);
  await pdf.waitFor();
  assert.equal(await pdf.getAttribute('data-test-pdf-key'),cachedKey);
  assert.equal(await previewBytes(),fixturePDF);
  assert.deepEqual(activeRequests().slice(-1).map(({id,action,hit}) => [id,action,hit]), [[project.id,'preview',true]]);
  assert.equal(calls.filter(([name])=>name==='compile').length,1);
  assert.equal(await downloadPDF(project.title),fixturePDF);
  assert.equal(activeRequests().length, 3);
  const scratch = 'scratch.tex';
  const scratchTreeItem = tree.getByRole('button',{name:scratch,exact:true});
  const refreshRefsTab = tabs.getByRole('button',{name:'refs.bib',exact:true});
  const refreshMainTab = tabs.getByRole('button',{name:'main.tex',exact:true});
  await tree.getByRole('button',{name:'refs.bib',exact:true}).click();
  project.files = [...project.files, {path:scratch,content:'Scratch',revision:1}];
  await refreshTree.click();
  await scratchTreeItem.click();
  await editor.press('End');
  await page.keyboard.insertText(' unsaved');
  const discardPrompt = page.waitForEvent('dialog').then(async dialog => {
    const message = dialog.message();
    await dialog.dismiss();
    return message;
  });
  await back.click();
  assert.equal(await discardPrompt,'Discard unsaved changes?');
  await projectHeading.waitFor();
  await editor.evaluate(element => { window.beforeTreeRefreshEditor = element; });
  const beforeRefreshUrl = await pdf.getAttribute('data-test-pdf-url');
  project.folders = ['new-directory'];
  await refreshTree.click();
  await tree.getByRole('button',{name:'new-directory',exact:true}).waitFor();
  assert.equal(await editor.innerText(),'Scratch unsaved');
  assert.equal(await editor.evaluate(element => element === window.beforeTreeRefreshEditor),true);
  assert.equal(await refreshRefsTab.count(),1);
  assert.equal(await refreshMainTab.count(),1);
  assert.equal(await pdf.getAttribute('data-test-pdf-url'),beforeRefreshUrl);
  project.files = project.files.filter(file => file.path !== scratch);
  project.folders = [];
  await refreshTree.click();
  await scratchTreeItem.waitFor({state:'detached'});
  assert.equal(await tabs.getByRole('button',{name:scratch,exact:true}).count(),0);
  assert.equal(await refreshRefsTab.getAttribute('aria-current'),'true');
  await page.getByRole('button',{name:'View recovered draft',exact:true}).click();
  assert.equal(await page.getByRole('textbox',{name:'Recovered draft'}).inputValue(),'Scratch unsaved');
  await page.getByRole('dialog',{name:'Project action'}).getByRole('button',{name:'Close',exact:true}).click();
  await refreshMainTab.click();
  assert.equal(activeRequests().length,3);
  assert.equal(await pdf.getAttribute('data-test-pdf-url'),beforeRefreshUrl);
  await pdf.evaluate(viewer => { window.compiledPreview = { viewer, url: viewer.dataset.testPdfUrl }; });
  const logs = page.getByRole('button',{name:'Compilation logs',exact:true});
  await logs.filter({hasText:'1'}).waitFor();
  assert.equal(await logs.evaluate(button => button.nextElementSibling?.getAttribute('aria-label')),'Version history');
  const [logsButton,historyButton,logsIcon,historyIcon] = await Promise.all([
    logs.boundingBox(),history.boundingBox(),logs.locator('svg').boundingBox(),history.locator('svg').boundingBox()
  ]);
  assert.ok(logsButton && historyButton && logsIcon && historyIcon);
  assert.equal(historyButton.y,logsButton.y);
  assert.ok(historyButton.x >= logsButton.x + logsButton.width);
  assert.deepEqual([historyButton.width,historyButton.height],[logsButton.width,logsButton.height]);
  assert.deepEqual([historyIcon.width,historyIcon.height],[logsIcon.width,logsIcon.height]);
  const firstLog = page.waitForResponse(response => response.url().includes('/compilation-logs/'));
  releaseFirstLog();
  await firstLog;
  assert.equal(await logs.getAttribute('aria-pressed'),'false');
  await logs.click();
  await page.getByText('Errors · 1').waitFor();
  await page.getByText('Warnings · 1').waitFor();
  assert.equal(await page.getByText('Stale compile error',{exact:true}).count(),0);
  await page.locator('summary').filter({hasText:'Undefined control sequence'}).click();
  await page.getByRole('button',{name:'main.tex:1',exact:true}).click();
  await logs.click();
  assert.match(await pdf.getAttribute('data-test-pdf-url'), /^blob:/);
  await editor.press('End');
  await editor.press('Space');
  await editor.press('A');
  await tabs.getByRole('button',{name:'main.tex',exact:true}).locator('[title="Unsaved changes"]').waitFor();
  await openFileMenu('main.tex');
  assert.deepEqual(await fileMenuLabels(),['Download','Rename','Delete']);
  assert.equal((await menuDownload('main.tex')).toString(),'Alpha beta gamma A');
  assert.equal(calls.some(([action]) => action === 'save'),false);
  await tree.getByRole('button',{name:'refs.bib',exact:true}).click();
  assert.equal(await editor.innerText(),'Bibliography');
  await tree.getByRole('button',{name:'figures',exact:true}).click();
  await tree.getByRole('button',{name:'plot.png',exact:true}).click();
  const figure = page.getByRole('img',{name:'figures/plot.png'});
  await figure.waitFor();
  await page.waitForFunction(() => document.querySelector('img[alt="figures/plot.png"]')?.naturalWidth === 1);
  assert.equal(figureRequests, 1);
  await openFileMenu('plot.png');
  assert.deepEqual(await menuDownload('plot.png'),image);
  assert.equal(await pdf.evaluate(viewer => window.compiledPreview.viewer === viewer && window.compiledPreview.url === viewer.dataset.testPdfUrl), true);
  await tabs.getByRole('button',{name:'Close figures/plot.png'}).click();
  assert.equal(await editor.innerText(),'Bibliography');
  await tabs.getByRole('button',{name:'main.tex',exact:true}).click();
  assert.equal(await editor.innerText(),'Alpha beta gamma A');
  await pasteWritingText(page,'B');
  assert.equal(await editor.innerText(),'Alpha beta gamma AB');
  assert.equal(await pdf.evaluate(viewer => window.compiledPreview.viewer === viewer && window.compiledPreview.url === viewer.dataset.testPdfUrl), true);
  await editor.press('Control+s');
  await waitForCompile();
  assert.deepEqual(calls.slice(-2).map(([name])=>name), ['save','compile']);
  assert.equal(calls.at(-1)[1].revisions['main.tex'],2);
  await editor.press('Meta+s');
  await waitForCompile();
  assert.deepEqual(calls.map(([name])=>name),['compile','save','compile','compile']);
  assert.equal(pickerCount,0);
  await editor.press('Control+a');
  const review = page.getByRole('region', {name:'Annotations'});
  const reviewButton = page.getByRole('button', {name:'Annotations', exact:true});
  const noteCount = reviewButton.locator('.writing-count');
  assert.equal(await noteCount.count(),0);
  await reviewButton.click();
  await review.getByLabel('Annotation text').fill('Please clarify the result.');
  await review.getByRole('button', {name:'Save'}).click();
  await review.getByText('Please clarify the result.', {exact:true}).waitFor();
  assert.equal(await noteCount.innerText(),'1');
  const presence = page.getByRole('group',{name:'Online viewers'});
  await presence.getByRole('button',{name:'Owner'}).waitFor();
  broadcastPresence({path:'main.tex',line:1,column:4});
  await presence.getByRole('button',{name:'Peer · main.tex:1'}).waitFor();
  const peerCaret = editor.locator('.cm-writing-peer-caret');
  await peerCaret.waitFor();
  assert.equal(await tree.getByRole('img',{name:'Open by Peer'}).count(),0);
  assert.equal(await tabs.getByRole('img',{name:'Open by Peer'}).count(),0);
  broadcastPresence();
  await peerCaret.waitFor({state:'detached'});
  const [avatar, download, title] = await Promise.all([
    presence.getByRole('button',{name:'Owner'}).boundingBox(),
    page.getByRole('button',{name:'Download PDF',exact:true}).boundingBox(),
    page.getByRole('heading',{name:'Test project',exact:true}).boundingBox()
  ]);
  assert.ok(avatar.y > title.y && Math.abs(avatar.y - download.y) < 5 && avatar.x < download.x);
  const readColors = () => review.evaluate(panel => {
    const styles = getComputedStyle(panel);
    return [styles.color, styles.backgroundColor, getComputedStyle(panel.querySelector('blockquote')).borderLeftColor];
  });
  const light = await readColors();
  const activeToolStyle = blue => reviewButton.evaluate((button, blue) => {
    const swatch = document.createElement('span');
    swatch.style.color = `var(--color-blue-${blue})`;
    button.append(swatch);
    const style = getComputedStyle(button);
    const values = [style.color,style.boxShadow,getComputedStyle(swatch).color];
    swatch.remove();
    return values;
  }, blue);
  const lightTool = await activeToolStyle(600);
  assert.equal(lightTool[0],lightTool[2]);
  assert.equal(lightTool[1],'none');
  await page.evaluate(() => document.documentElement.classList.add('dark'));
  const dark = await readColors();
  const darkTool = await activeToolStyle(400);
  assert.equal(darkTool[0],darkTool[2]);
  assert.equal(darkTool[1],'none');
  assert.ok(light.every((color, i) => color !== dark[i]), 'review text, background and quote marker switch themes');
  assert.equal(await reviewButton.getAttribute('aria-pressed'), 'true');
  await page.evaluate(() => document.documentElement.classList.remove('dark'));
  assert.deepEqual(await readColors(), light);
  assert.deepEqual(calls.at(-1), ['annotation',{path:'main.tex',revision:2,start:0,end:19,content:'Please clarify the result.'}]);
  await tabs.getByRole('button',{name:'refs.bib',exact:true}).click();
  await review.waitFor({state:'hidden'});
  assert.equal(await noteCount.count(),0);
  await reviewButton.click();
  await review.getByText('No annotations yet').waitFor();
  await tabs.getByRole('button',{name:'main.tex',exact:true}).click();
  assert.equal(await noteCount.innerText(),'1');
  await reviewButton.click();
  await review.getByRole('button', {name:'Alpha beta gamma AB'}).click();
  assert.equal(await page.evaluate(() => window.getSelection().toString()), 'Alpha beta gamma AB');
  await review.getByRole('button', {name:'Delete annotation'}).click();
  await review.getByText('No annotations yet').waitFor();
  await noteCount.waitFor({state:'detached'});
  await review.getByRole('button', {name:'Close'}).click();
  const aiButton = page.getByRole('button',{name:'AI writing',exact:true});
  assert.equal(await aiButton.innerText(),'');
  const proofreadingOrder = await page.getByRole('button',{name:'English proofreading',exact:true}).boundingBox();
  assert.ok(proofreadingOrder.x < (await aiButton.boundingBox()).x);
  const aiTooltip = page.getByRole('tooltip',{name:'AI writing',exact:true});
  await aiTooltip.waitFor({state:'hidden'});
  await aiButton.hover();
  await aiTooltip.waitFor();
  await editor.press('Control+End');
  await aiButton.click();
  const assistant = page.getByRole('region',{name:'AI writing'});
  const addSelection = assistant.getByRole('button',{name:'Add selection'});
  const surface = assistant.locator('[data-test-chat-id="draft-writing"][data-test-model-id="fixture-model"]');
  const conversationDraft = surface.getByRole('textbox',{name:'Conversation draft'});
  await conversationDraft.waitFor().catch(async error => {
    throw new Error(`${error.message}\n${await assistant.ariaSnapshot()}\nConversation requests: ${JSON.stringify(conversationRequests)}\n${errors.join('\n')}`);
  });
  assert.equal(await aiButton.getAttribute('aria-expanded'),'true');
  assert.equal(await addSelection.isDisabled(),true);
  assert.equal(await conversationDraft.inputValue(),'');
  assert.equal(await assistant.getByText('Paid by PI', {exact:false}).count(),0);
  await page.setViewportSize({width:1800,height:1000});
  const assistantResizer = page.getByRole('button',{name:'Resize PDF preview'});
  await assistantResizer.press('Home');
  for (let step=0;step<35;step++) await assistantResizer.press('ArrowLeft');
  const sourceWithAssistant = await page.getByRole('group',{name:'Open files'}).boundingBox();
  assert.ok(sourceWithAssistant.width >= 259,'PDF resizing must retain readable source beside AI writing');
  const assistantBounds = await assistant.boundingBox();
  assert.ok(sourceWithAssistant.x + sourceWithAssistant.width < assistantBounds.x);
  await assistantResizer.press('Home');
  await page.setViewportSize({width:1400,height:900});
  await editor.press('Control+End');
  await editor.press('Control+Shift+ArrowLeft');
  await editor.press('Control+Shift+ArrowLeft');
  assert.equal(await page.evaluate(() => window.getSelection().toString()),'gamma AB');
  const original = await editor.innerText();
  assert.equal(original,'Alpha beta gamma AB');
  const saved = project.files.find(file => file.path === 'main.tex');
  const saveCount = calls.filter(([action]) => action === 'save').length;
  await addSelection.click();
  const expectedDraft = '`main.tex` L1\n```latex\ngamma AB\n```\n';
  await page.waitForFunction(() => document.querySelector('textarea[aria-label="Conversation draft"]')?.value);
  assert.equal(await conversationDraft.inputValue(),expectedDraft);
  assert.deepEqual(conversationRequests,[{model_id:'fixture-model',new:false}]);
  assert.equal(await editor.innerText(),original);
  assert.deepEqual(project.files.find(file => file.path === 'main.tex'),saved);
  assert.equal(calls.filter(([action]) => action === 'save').length,saveCount);
  assert.equal(popupCount,0);
  const compilesBeforeSourceLink = calls.filter(([action]) => action === 'compile').length;
  const figureReadsBeforeLink = figureRequests;
  await surface.getByRole('button',{name:'figures/plot.png',exact:true}).click();
  await figure.waitFor();
  await page.waitForFunction(() => document.querySelector('img[alt="figures/plot.png"]')?.naturalWidth === 1);
  assert.equal(figureRequests, figureReadsBeforeLink + 1);
  await surface.getByRole('button',{name:'metadata.txt:2',exact:true}).click();
  await page.waitForFunction(() => window.getSelection().toString() === 'Second source line.');
  assert.equal((await editor.innerText()).trimEnd(), metadataContent.trimEnd());
  await surface.getByRole('button',{name:'main.tex:1',exact:true}).click();
  await page.waitForFunction(() => window.getSelection().toString() === 'Alpha beta gamma AB');
  assert.equal(await editor.innerText(), original);
  assert.equal(calls.filter(([action]) => action === 'compile').length, compilesBeforeSourceLink);
  assert.equal(await conversationDraft.inputValue(), expectedDraft);
  await assistant.getByRole('button',{name:'Close'}).click();
  await assistant.waitFor({state:'hidden'});
  assert.equal(await aiButton.getAttribute('aria-expanded'),'false');
  await editor.press('End');
  await page.keyboard.insertText('\n' + String.raw`\begin{equation}
m_t=\left\{
\begin{aligned}
  &\mathrm{G}, && \bar\ell_t\le\theta_1\\
  &\mathrm{T}, && \theta_1<\bar\ell_t\le\theta_2\\
  &\mathrm{E}, && \bar\ell_t>\theta_2
\end{aligned}\right.
\label{eq:8}
\end{equation}`);
  await editor.press('ArrowUp');
  const formula = page.locator('.writing-math-tooltip');
  await formula.locator('.katex-display .katex-html').waitFor({timeout:5000});
  await page.evaluate(() => document.fonts.ready);
  const formulaLayout = () => formula.evaluate(tooltip => {
    const math = tooltip.querySelector('.katex');
    const html = math.querySelector('.katex-html');
    const rows = [...html.querySelectorAll('.mtable .mathrm')].filter(element => ['G', 'T', 'E'].includes(element.textContent));
    const boxes = rows.map(row => {
      const {x,y,height,bottom} = row.getBoundingClientRect();
      return {text:row.textContent,x,y,height,bottom};
    });
    const style = getComputedStyle(tooltip);
    return {
      boxes, width:tooltip.clientWidth, height:tooltip.clientHeight, display:getComputedStyle(math.parentElement).display,
      mathmlPosition:getComputedStyle(math.querySelector('.katex-mathml')).position,
      alignedColumns:getComputedStyle(html.querySelector('.mtable .vlist-t')).display,
      font:getComputedStyle(math).fontFamily, radius:style.borderRadius, backdrop:style.backdropFilter,
      color:style.color, background:style.backgroundColor,
    };
  });
  const lightFormula = await formulaLayout();
  assert.deepEqual(lightFormula.boxes.map(box => box.text),['G','T','E']);
  assert.ok(lightFormula.boxes.every((box, i, boxes) => box.height > 0 && (!i || box.y >= boxes[i - 1].bottom)));
  assert.ok(lightFormula.boxes.every(box => Math.abs(box.x - lightFormula.boxes[0].x) <= 1));
  assert.ok(lightFormula.height >= lightFormula.boxes.at(-1).bottom - lightFormula.boxes[0].y);
  assert.equal(lightFormula.display,'block');
  assert.equal(lightFormula.mathmlPosition,'absolute');
  assert.equal(lightFormula.alignedColumns,'inline-table');
  assert.match(lightFormula.font,/KaTeX_Main/);
  assert.ok(parseFloat(lightFormula.radius) >= 8);
  assert.match(lightFormula.backdrop,/blur\([1-9]/);
  assert.match(lightFormula.background,/rgba\(/);
  await page.evaluate(() => document.documentElement.classList.add('dark'));
  const darkFormula = await formulaLayout();
  assert.notEqual(darkFormula.color,lightFormula.color);
  assert.notEqual(darkFormula.background,lightFormula.background);
  assert.match(darkFormula.background,/rgba\(/);
  assert.deepEqual([darkFormula.width,darkFormula.height,darkFormula.radius,darkFormula.backdrop],
    [lightFormula.width,lightFormula.height,lightFormula.radius,lightFormula.backdrop]);
  await page.evaluate(() => document.documentElement.classList.remove('dark'));
  await editor.press('Control+a');
  await page.keyboard.insertText('Final result.');
  const folder = tree.getByRole('button',{name:'figures',exact:true});
  const dataTransfer = await page.evaluateHandle(() => {
    const data = new DataTransfer(); data.items.add(new File(['fixture'], 'captions.txt')); return data;
  });
  await folder.dispatchEvent('dragover',{dataTransfer});
  await page.getByRole('status').filter({hasText:'Drop to upload'}).waitFor();
  await folder.dispatchEvent('drop',{dataTransfer});
  await tree.getByRole('button',{name:'captions.txt',exact:true}).waitFor();
  assert.deepEqual(uploadedSources.at(-1),{path:'figures/captions.txt',name:'captions.txt',content:'fixture',revision:0});
  await page.getByRole('button',{name:'Invite collaborators',exact:true}).click();
  const projectAction = page.getByRole('dialog',{name:'Project action'});
  const collaboratorStatus = (member, status) => projectAction.getByRole('button',{name:`Remove ${member}`,exact:true})
    .locator('xpath=../..').getByText(status,{exact:true});
  await collaboratorStatus('Member 32', 'Awaiting acceptance').waitFor();
  await collaboratorStatus('Member 33', 'Accepted').waitFor();
  const permission = member => projectAction.getByRole('combobox',{name:`Permissions · ${member}`});
  const setPermission = async (member, label) => {
    const control = permission(member);
    await control.click();
    const menuId = await control.getAttribute('aria-controls');
    assert.ok(menuId, 'Permission selector owns its menu');
    await page.locator(`[id=${JSON.stringify(menuId)}]`).getByRole('option',{name:label,exact:true}).click();
  };
  assert.equal(await permission('Member 32').innerText(),'Can edit');
  assert.equal(await permission('Member 33').innerText(),'Can view');
  await setPermission('Member 33', 'Can edit');
  await projectAction.getByRole('checkbox',{name:'Member 01',exact:true}).click();
  await setPermission('Member 01', 'Can view');
  memberSelection = memberSelection.map(member => member.user_id === 'member-32' ? {...member,status:'accepted'} : member);
  await page.evaluate(() => window.writingInvitationEvent({invitation_id:'member-32-answered'}));
  await collaboratorStatus('Member 32', 'Accepted').waitFor();
  assert.equal(await permission('Member 33').innerText(),'Can edit');
  assert.equal(await permission('Member 01').innerText(),'Can view');
  await projectAction.getByRole('button',{name:'Next'}).click();
  const secondPageChoice = projectAction.getByRole('checkbox',{name:'Member 31',exact:true});
  await secondPageChoice.click();
  assert.equal(await secondPageChoice.getAttribute('aria-checked'),'true');
  const memberSearch = projectAction.getByRole('textbox',{name:'Search'});
  await memberSearch.fill('member02@lab.invalid');
  await memberSearch.press('Enter');
  await projectAction.getByRole('checkbox',{name:'Member 02',exact:true}).waitFor();
  assert.equal(await projectAction.getByRole('checkbox').count(),1);
  await projectAction.getByRole('button',{name:'Remove Member 32',exact:true}).click();
  await projectAction.getByRole('button',{name:'Save',exact:true}).click();
  await projectAction.waitFor({state:'hidden'});
  assert.deepEqual(calls.at(-1),['share',{user_ids:['member-33','member-01','member-31'],viewer_ids:['member-01']}]);
  assert.deepEqual(memberRequests,[
    {query:'',offset:0,limit:30},{query:'',offset:0,limit:1},{query:'',offset:30,limit:30},{query:'member02@lab.invalid',offset:0,limit:30}
  ]);
  assert.deepEqual(globalDirectoryRequests,[]);
  await back.click();
  await actions.click();
  await page.getByRole('menuitem',{name:'Move to research group'}).click();
  await projectAction.getByLabel('Research group').click();
  await page.getByRole('option',{name:'Research Lab',exact:true}).click();
  await projectAction.getByRole('button',{name:'Move',exact:true}).click();
  await projectAction.waitFor({state:'hidden'});
  assert.deepEqual(calls.at(-1),['move',{group_id:'lab'}]);
  const beforeNavigationRequests = invitationRequests;
  await page.getByRole('button',{name:'Book collection',exact:true}).click();
  await page.getByRole('button',{name:'Book collection',pressed:true}).waitFor();
  await writingDot.waitFor();
  invitations.push(invitation('new-invite','new-project','New invitation'));
  const refreshedInvitations = page.waitForResponse(response => response.url().endsWith('/invitations'));
  await page.evaluate(() => window.writingInvitationEvent());
  assert.equal((await refreshedInvitations).status(),200);
  await page.getByRole('button',{name:/Writing/}).click();
  await page.getByRole('region',{name:'Writing invitations'}).getByText('New invitation',{exact:true}).waitFor();
  await writingDot.waitFor();
  assert.equal(invitationRequests,beforeNavigationRequests + 1);
  invitations = invitations.filter(item => item.id !== 'new-invite');
  await page.evaluate(() => window.writingInvitationEvent({invitation_id:'new-invite'}));
  await page.getByText('New invitation',{exact:true}).waitFor({state:'hidden'});
  assert.equal(invitationRequests,beforeNavigationRequests + 1);
  const incomingList = page.getByRole('region',{name:'Writing invitations'});
  const beforeDecisionRequests = invitationRequests;
  const rejectInvite = incomingList.getByRole('listitem').filter({hasText:'Rejected project'}).getByRole('button',{name:'Reject'});
  await rejectInvite.hover();
  await page.getByRole('tooltip').filter({hasText:/^Reject$/}).waitFor();
  assert.equal(await rejectInvite.locator('svg[aria-hidden="true"]').count(),1);
  await rejectInvite.click();
  await incomingList.getByText('Rejected project',{exact:true}).waitFor({state:'hidden'});
  assert.deepEqual(calls.at(-1),['reject','reject-me']);
  await writingDot.waitFor();
  const acceptInvite = incomingList.getByRole('listitem').filter({hasText:'Accepted project'}).getByRole('button',{name:'Accept',exact:true});
  await acceptInvite.hover();
  await page.getByRole('tooltip').filter({hasText:/^Accept$/}).waitFor();
  assert.equal(await acceptInvite.locator('svg[aria-hidden="true"]').count(),1);
  await acceptInvite.click();
  await page.getByRole('heading',{name:'Accepted project',exact:true}).waitFor();
  await editor.locator('xpath=self::*[@contenteditable="true"]').waitFor();
  assert.deepEqual(calls.at(-1),['accept','accept-me']);
  assert.equal(await page.getByText('Read-only',{exact:true}).count(),0);
  await pdf.waitFor();
  assert.equal(await previewBytes(),sharedPDF);
  assert.equal(await pdf.getAttribute('data-test-pdf-key'), JSON.stringify([incoming.id, incoming.entry]));
  assert.deepEqual(activeRequests().slice(-1).map(({id,action,hit}) => [id,action,hit]),[[incoming.id,'preview',true]]);
  const beforeSharedRefresh = activeRequests().length;
  incomingServerSnapshot = {...incoming,folders:['shared-directory']};
  await refreshTree.click();
  await tree.getByRole('button',{name:'shared-directory',exact:true}).waitFor();
  assert.equal(collaborationConnections,1);
  assert.equal(await editor.getAttribute('contenteditable'),'true');
  assert.equal(activeRequests().length,beforeSharedRefresh);
  incomingServerSnapshot = incoming;
  assert.equal(await downloadPDF(incoming.title),sharedPDF);
  assert.deepEqual(activeRequests().at(-1),{id:incoming.id,action:'compile',hit:true,
    form:{...snapshot(incoming),preview_key:'b'.repeat(64)}});
  incomingServerSnapshot = {...incoming,files:incoming.files.map(file => file.path === 'refs.bib' ? {...file,revision:2} : file)};
  assert.equal(await downloadPDF(incoming.title),updatedSharedPDF);
  assert.equal(activeRequests().at(-1).hit,false);
  assert.equal(activeRequests().at(-1).form.revisions['refs.bib'],1);
  assert.equal(await previewBytes(),updatedSharedPDF);
  assert.equal(await page.getByRole('button',{name:'Move to Trash',exact:true}).count(),0);
  await editor.click();
  await pasteWritingText(page, 'local draft before read-only');
  await page.waitForFunction(() => document.querySelector('.cm-content')?.textContent.includes('local draft before read-only'));
  incomingServerSnapshot = {...incoming,editable:false};
  await refreshTree.click();
  await page.getByText('Read-only',{exact:true}).waitFor();
  assert.equal(await editor.getAttribute('contenteditable'),'false');
  assert.equal(await editor.getAttribute('aria-readonly'),'true');
  await editor.press('Control+a');
  await editor.press('Backspace');
  await editor.press('r');
  const ime = await page.context().newCDPSession(page);
  await ime.send('Input.imeSetComposition',{text:'输入法',selectionStart:3,selectionEnd:3});
  await ime.send('Input.insertText',{text:'输入法'});
  await ime.detach();
  assert.equal(await editor.textContent(),incoming.files[0].content);
  await page.getByRole('button',{name:'View recovered draft'}).click();
  const recovered = page.getByRole('textbox',{name:'Recovered draft'});
  assert.match(await recovered.inputValue(),/local draft before read-only/);
  await page.getByRole('dialog').filter({has:recovered}).getByRole('button',{name:'Close'}).click();
  assert.equal(collaborationConnections,1);
  await back.click();
  await incomingList.waitFor({state:'hidden'});
  await page.getByRole('button',{name:'Writing',exact:true}).waitFor();
  assert.equal(await writingDot.count(),0);
  assert.equal(invitationRequests,beforeDecisionRequests);
  await page.reload();
  await mount(page);
  await openFromList(project.title);
  await downloadPDF(project.title);
  const syncControls = page.getByRole('group',{name:'SyncTeX'});
  const previewResizer = page.getByRole('button',{name:'Resize PDF preview'});
  const locatePDF = page.getByRole('button',{name:'Locate in PDF',exact:true});
  const locateSource = page.getByRole('button',{name:'Locate in TeX source',exact:true});
  await locatePDF.waitFor();
  const [control, separator, source, preview] = await Promise.all([
    syncControls.boundingBox(), previewResizer.boundingBox(), tabs.boundingBox(), pdf.boundingBox()
  ]);
  assert.equal(await syncControls.evaluate(element => getComputedStyle(element).position),'absolute');
  assert.ok(Math.abs((control.x + control.width / 2) - (separator.x + separator.width / 2)) < 1);
  assert.ok(Math.abs((control.y + control.height / 2) - (separator.y + separator.height / 2)) < 1);
  assert.ok(source.x + source.width <= control.x && control.x + control.width <= preview.x);
  assert.ok(preview.x - (source.x + source.width) <= 33);
  const syncColors = () => syncControls.evaluate(element => {
    const style = getComputedStyle(element);
    return [style.backgroundColor,style.color,style.borderColor];
  });
  const lightSyncColors = await syncColors();
  await page.evaluate(() => document.documentElement.classList.add('dark'));
  assert.ok((await syncColors()).every((color,index) => color !== lightSyncColors[index]));
  await page.evaluate(() => document.documentElement.classList.remove('dark'));

  const dragX = separator.x + separator.width / 2;
  await page.mouse.move(dragX, separator.y + 20);
  await page.mouse.down();
  await page.mouse.move(dragX - 60,separator.y + 20,{steps:5});
  await page.mouse.up();
  const dragged = await syncControls.boundingBox();
  assert.ok(Math.abs(dragged.x - (control.x - 60)) < 1);
  await previewResizer.press('ArrowRight');
  assert.ok(Math.abs((await syncControls.boundingBox()).x - (dragged.x + 24)) < 1);
  await previewResizer.press('Home');
  assert.ok(Math.abs((await syncControls.boundingBox()).x - control.x) < 1);

  const roundTrip = async compact => {
    const sourcePanel = page.getByRole('button',{name:'TeX source',exact:true});
    const pdfPanel = page.getByRole('button',{name:'PDF preview',exact:true});
    if (compact) await sourcePanel.click();
    await editor.press('Home');
    if (compact) await locatePDF.click();
    else {
      await previewResizer.press('Tab');
      assert.equal(await locatePDF.evaluate(button => button === document.activeElement && button.matches(':focus-visible')),true);
      await page.keyboard.press('Enter');
    }
    await page.waitForFunction(() => window.lastPdfRegion?.width === 22);
    if (compact) assert.equal(await pdfPanel.getAttribute('aria-pressed'), 'true');
    assert.equal(await pdf.getAttribute('data-test-highlight'),'1');
    assert.deepEqual(pdfRequests.at(-1).form.path, 'main.tex');
    assert.deepEqual(Object.keys(pdfRequests.at(-1).form.revisions),['main.tex']);
    assert.equal(pdfRequests.at(-1).form.line, 1);
    if (compact) await locateSource.click();
    else await locateSource.press('Space');
    await page.waitForFunction(() => window.getSelection().toString() === document.querySelector('.cm-content .cm-line')?.innerText);
    assert.deepEqual([pdfRequests.at(-1).form.page,pdfRequests.at(-1).form.x,pdfRequests.at(-1).form.y],[1,12,34]);
    assert.equal('figures/plot.png' in pdfRequests.at(-1).form.revisions,false);
    if (compact) assert.equal(await sourcePanel.getAttribute('aria-pressed'), 'true');
  };
  await roundTrip(false);
  await page.setViewportSize({width:390,height:844});
  await page.evaluate(() => { window.lastPdfRegion = undefined; window.writingCompact.set(true); });
  await syncControls.waitFor({state:'detached'});
  await roundTrip(true);
  await page.setViewportSize({width:1400,height:900});
  await page.evaluate(() => window.writingCompact.set(false));

  const beforeDoubleClick = activeRequests().length;
  let releaseSyncCompile;
  holdSyncCompile = new Promise(resolve => { releaseSyncCompile = resolve; });
  await editor.press('End');
  await editor.press('Enter');
  await pasteWritingText(page, 'Locate this new line');
  const syncCompile = page.waitForRequest(request => request.method() === 'POST' && request.url().endsWith('/tools/compile'));
  await editor.locator('.cm-line').last().dblclick();
  await syncCompile;
  await locatePDF.click();
  await page.evaluate(() => window.lastPdfRegion = undefined);
  releaseSyncCompile();
  holdSyncCompile = undefined;
  await page.waitForFunction(() => window.lastPdfRegion?.width === 22);
  assert.equal(activeRequests().length, beforeDoubleClick + 1);
  assert.equal(pdfRequests.at(-1).form.line, 2);
  assert.equal(pdfRequests.at(-1).form.revisions['main.tex'], project.files.find(file => file.path === 'main.tex').revision);

  syncMapExpired = true;
  const beforeReverseClick = pdfRequests.length;
  await pdf.dblclick();
  await page.waitForFunction(() => window.getSelection().toString() === document.querySelector('.cm-content .cm-line')?.innerText);
  assert.deepEqual(pdfRequests.slice(beforeReverseClick).map(request => request.action), ['locate-source','compile','locate-source']);

  const historyViewport = await page.addStyleTag({content:'body { height: 100dvh; }'});
  const pdfRequestsBeforeHistory = activeRequests().length;
  const historyPage = page.getByRole('region',{name:'Version history',exact:true});
  const timeline = historyPage.getByRole('complementary',{name:'Version history',exact:true});
  const changes = historyPage.getByRole('region',{name:'Changes',exact:true});
  const edited = timeline.getByRole('button',{name:/Edited.*main\.tex \+2.*Owner, Peer/});
  const older = timeline.getByRole('button',{name:/Renamed project.*Owner/});
  const backToEditor = historyPage.getByRole('button',{name:'Back to editor',exact:true});
  const changedFiles = changes.getByRole('navigation',{name:'Changed files',exact:true});
  const historyMainTab = tabs.getByRole('button',{name:'main.tex',exact:true});
  const scroller = page.locator('.cm-scroller');
  const editorUrl = page.url();
  await pdf.evaluate(viewer => { window.historyPreview = {viewer,url:viewer.dataset.testPdfUrl}; });
  const originalSource = await editor.innerText();
  await editor.press('Control+End');
  await pasteWritingText(page, '\n' + 'History draft line\n'.repeat(120) + 'Draft marker');
  await editor.press('Shift+Home');
  const selectionText = () => page.evaluate(() => window.getSelection().toString());
  assert.equal(await selectionText(), 'Draft marker');
  await historyMainTab.locator('[title="Unsaved changes"]').waitFor();
  await page.waitForFunction(() => document.querySelector('.cm-scroller').scrollTop > 0);
  const scrollBeforeHistory = await scroller.evaluate(element => element.scrollTop);
  await editor.evaluate(node => { window.historySource = node; });
  const checkHistoryPreview = async () => {
    assert.equal(await pdf.evaluate(viewer => window.historyPreview.viewer === viewer && window.historyPreview.url === viewer.dataset.testPdfUrl), true);
    assert.equal(await previewBytes(), fixturePDF);
    assert.equal(activeRequests().length, pdfRequestsBeforeHistory);
  };
  const checkEditorAfterHistory = async () => {
    await historyPage.waitFor({state:'detached'});
    assert.equal(page.url(), editorUrl);
    await page.waitForFunction(() => document.activeElement?.getAttribute('aria-label') === 'Version history');
    assert.equal(await historyMainTab.getAttribute('aria-current'), 'true');
    assert.equal(await editor.evaluate(node => node === window.historySource), true);
    assert.equal(await scroller.evaluate(element => element.scrollTop), scrollBeforeHistory);
    await editor.evaluate(node => node.focus({preventScroll:true}));
    assert.equal(await selectionText(), 'Draft marker');
    await historyMainTab.locator('[title="Unsaved changes"]').waitFor();
    await checkHistoryPreview();
  };
  await history.click();
  await page.waitForURL(url => url.searchParams.get('history') === project.id);
  await historyPage.getByRole('heading',{name:'Version history',exact:true}).waitFor();
  await page.getByRole('heading',{name:project.title,exact:true}).waitFor();
  const [sidebarBox, presenceBox, historyBox] = await Promise.all([
    page.locator('#library-writing-sidebar').boundingBox(), page.locator('[data-writing-project-context]').boundingBox(), historyPage.boundingBox()
  ]);
  assert.ok(historyBox.x >= sidebarBox.x + sidebarBox.width);
  assert.ok(historyBox.y >= presenceBox.y + presenceBox.height);
  await editor.waitFor({state:'hidden'});
  await timeline.getByRole('heading',{name:'November 22, 2026',exact:true}).waitFor().catch(async error => {
    throw new Error(`${error.message}\n${await historyPage.ariaSnapshot()}\nHistory requests: ${JSON.stringify({historyLists,historyDetails})}\n${errors.join('\n')}`);
  });
  assert.equal(await edited.getAttribute('aria-pressed'), 'true');
  assert.equal(await edited.locator('time').getAttribute('datetime'), '2026-11-21T21:30:00.000Z');
  await changes.getByText('-Previous result.',{exact:true}).waitFor();
  await changes.getByText('+Current result.',{exact:true}).waitFor();
  await changedFiles.getByRole('button',{name:'refs.bib',exact:true}).click();
  await changes.getByText('-Old citation.',{exact:true}).waitFor();
  await changes.getByText('+Corrected citation.',{exact:true}).waitFor();
  assert.equal(await changedFiles.getByRole('button',{name:'refs.bib',exact:true}).getAttribute('aria-current'), 'true');
  assert.equal(await changes.getByText('+Current result.',{exact:true}).count(), 0);
  const longPathButton = changedFiles.getByRole('button',{name:longHistoryPath,exact:true});
  await longPathButton.click();
  const longLine = changes.getByText('+' + longHistoryLine,{exact:true});
  await longLine.waitFor();
  for (const element of [longPathButton.getByText(longHistoryPath,{exact:true}), longLine]) {
    assert.equal(await element.evaluate(node => node.scrollWidth <= node.clientWidth && node.clientHeight > Number.parseFloat(getComputedStyle(node).lineHeight)), true);
  }
  assert.equal(await longLine.evaluate(node => getComputedStyle(node).fontFamily),
    await editor.evaluate(node => getComputedStyle(node).fontFamily));
  const loadMore = timeline.getByRole('button',{name:'Load More',exact:true});
  await loadMore.click();
  await timeline.getByRole('heading',{name:'November 21, 2026',exact:true}).waitFor();
  assert.equal(await timeline.getByRole('button').count(), 2);
  await older.click();
  await changes.getByText(`Working title \u2192 ${project.title}`,{exact:true}).waitFor();
  assert.equal(await changes.getByLabel('File changes').count(), 0);
  assert.deepEqual(historyLists, [null,historyCursor]);
  assert.deepEqual(historyDetails, [[edit.id,null],[edit.id,'refs.bib'],[edit.id,longHistoryPath],[rename.id,null]]);
  await checkHistoryPreview();
  await backToEditor.click();
  await checkEditorAfterHistory();
  await page.goForward();
  await page.waitForURL(url => url.searchParams.get('history') === project.id);
  await changes.getByText('+Current result.',{exact:true}).waitFor();
  await page.goBack();
  await checkEditorAfterHistory();
  await editor.press('Control+z');
  assert.equal(await editor.innerText(), originalSource);

  await page.setViewportSize({width:390,height:844});
  await page.evaluate(() => window.writingCompact.set(true));
  await page.getByRole('button',{name:'PDF preview',exact:true}).click();
  await history.click();
  await historyPage.getByRole('button',{name:'File tree',exact:true}).waitFor();
  await edited.waitFor();
  await changes.waitFor({state:'hidden'});
  await edited.click();
  await changes.getByText('+Current result.',{exact:true}).waitFor();
  await timeline.waitFor({state:'hidden'});
  await changes.getByRole('button',{name:'Version history',exact:true}).click();
  await edited.waitFor();
  await changes.waitFor({state:'hidden'});
  await backToEditor.click();
  await history.waitFor();
  await checkHistoryPreview();
  await page.setViewportSize({width:1400,height:900});
  await page.evaluate(() => window.writingCompact.set(false));
  await historyViewport.evaluate(style => style.remove());

  const sidebarTrash = page.locator('#library-writing-sidebar').getByRole('button',{name:'Trash',exact:true});
  await sidebarTrash.click();
  await projectAction.getByText('Trash is empty',{exact:true}).waitFor();
  await projectAction.getByRole('button',{name:'Close',exact:true}).click();
  await projectMore.click();
  await page.getByRole('menuitem',{name:'Move to Trash',exact:true}).click();
  await page.getByRole('dialog',{name:'Move to Trash'}).getByRole('button',{name:'Move to Trash',exact:true}).click();
  await back.waitFor({state:'hidden'});
  assert.equal(trashed,true);
  await page.reload();
  await mount(page);
  await sidebarTrash.click();
  await projectAction.getByRole('button',{name:`Project actions for ${project.title}`,exact:true}).click();
  await page.getByRole('menuitem',{name:'Restore',exact:true}).click();
  await projectAction.getByText('Trash is empty',{exact:true}).waitFor();
  await projectAction.getByRole('button',{name:'Close',exact:true}).click();
  await projectButton(project.title).waitFor();
  assert.equal(trashed,false);
  assert.deepEqual(trashRequests,['list','delete','list','restore']);
  await openFromList(noCollaboratorProject.title);
  await page.getByText('Read-only',{exact:true}).waitFor();
  noCollaboratorProject.folders = ['reader-directory'];
  await refreshTree.click();
  await tree.getByRole('button',{name:'reader-directory',exact:true}).waitFor();
  await openFileMenu('reader-directory');
  assert.deepEqual(await fileMenuLabels(),['Download']);
  const readerDownload = await JSZip.loadAsync(await menuDownload('reader-directory.zip'));
  assert.deepEqual(Object.keys(readerDownload.files),['reader-directory/']);
  assert.deepEqual(sourceDownloads.at(-1),{pathname:'/api/v1/library/tex/projects/no-collaborators/source.zip',path:'reader-directory'});
  assert.deepEqual(viewerWrites,[]);
  assert.equal(await editor.getAttribute('contenteditable'),'false');
  await editor.click();
  await editor.press('Control+a');
  await page.keyboard.type('viewer typing');
  await pasteWritingText(page,'viewer paste');
  assert.equal(await editor.textContent(),'Alpha beta gamma');
  assert.equal(await page.getByRole('button',{name:'Save',exact:true}).isDisabled(),true);
  const readerCompilePath = `/projects/${noCollaboratorProject.id}/tools/compile`;
  const waitForReaderCompile = () => page.waitForResponse(response =>
    response.url().endsWith(readerCompilePath) && response.request().method() === 'POST');
  const [shortcutCompile] = await Promise.all([waitForReaderCompile(), page.keyboard.press('Control+s')]);
  assert.equal(shortcutCompile.status(),200);
  assert.deepEqual(shortcutCompile.request().postDataJSON(),{...snapshot(noCollaboratorProject),preview_key:null});
  await pdf.waitFor();
  assert.equal(await previewBytes(),fixturePDF);
  await tree.getByRole('button',{name:'refs.bib',exact:true}).click();
  assert.equal(await editor.textContent(),'Bibliography');
  assert.equal(await editor.getAttribute('contenteditable'),'false');
  await tree.getByRole('button',{name:'main.tex',exact:true}).click();
  assert.equal(await editor.textContent(),'Alpha beta gamma');
  assert.equal(viewerCollaborationConnections,0);
  await openFileMenu('attachment.pdf');
  assert.deepEqual(await fileMenuLabels(),['Download']);
  assert.equal((await menuDownload('attachment.pdf')).toString(),fixturePDF);
  await openFileMenu('main.tex');
  assert.equal((await menuDownload('main.tex')).toString(),'Alpha beta gamma');
  const updatedReaderContent = 'The owner updated this file.';
  noCollaboratorProject.files = noCollaboratorProject.files.map(file =>
    file.path === 'main.tex' ? {...file,content:updatedReaderContent,revision:2} : file);
  const previousReaderPDF = await pdf.getAttribute('data-test-pdf-url');
  const [buttonCompile] = await Promise.all([
    waitForReaderCompile(), page.getByRole('button',{name:'Compile',exact:true}).click()
  ]);
  assert.equal(buttonCompile.request().postDataJSON().revisions['main.tex'],2);
  await page.waitForFunction(previous => document.querySelector('[data-test-pdf-url]')?.dataset.testPdfUrl !== previous, previousReaderPDF);
  assert.equal(await previewBytes(),viewerPDF);
  assert.equal(await editor.textContent(),updatedReaderContent);
  assert.equal(await downloadPDF(noCollaboratorProject.title),viewerPDF);
  await page.evaluate(() => window.lastPdfRegion = undefined);
  await locatePDF.click();
  await page.waitForFunction(() => window.lastPdfRegion?.width === 22);
  assert.equal(pdfRequests.at(-1).form.revisions['main.tex'],2);
  await editor.press('Home');
  assert.equal(await page.evaluate(() => window.getSelection().toString()),'');
  syncMapExpired = true;
  const beforeViewerReverse = pdfRequests.length;
  await locateSource.click();
  await page.waitForFunction(text => window.getSelection().toString() === text, updatedReaderContent);
  assert.deepEqual(pdfRequests.slice(beforeViewerReverse).map(request => request.action),['locate-source','compile','locate-source']);
  await back.click();
  const [rowDownload] = await Promise.all([
    page.waitForEvent('download'), page.getByRole('button',{name:`Download PDF for ${noCollaboratorProject.title}`,exact:true}).click()
  ]);
  assert.equal(rowDownload.suggestedFilename(),`${noCollaboratorProject.title}.pdf`);
  assert.equal(fs.readFileSync(await rowDownload.path(),'utf8'),viewerPDF);
  await projectTable.getByRole('checkbox',{name:noCollaboratorProject.title,exact:true}).click();
  await projectTable.getByRole('checkbox',{name:project.title,exact:true}).click();
  const [listedViewerPDF, listedOwnerPDF] = await Promise.all([
    page.waitForEvent('download', download => download.suggestedFilename() === `${noCollaboratorProject.title}.pdf`),
    page.waitForEvent('download', download => download.suggestedFilename() === `${project.title}.pdf`),
    page.getByRole('button',{name:'Download PDF',exact:true}).click()
  ]);
  assert.equal(fs.readFileSync(await listedViewerPDF.path(),'utf8'),viewerPDF);
  assert.equal(fs.readFileSync(await listedOwnerPDF.path(),'utf8'),fixturePDF);
  await openFromList(noCollaboratorProject.title);
  await openDictionary();
  await dictionaryDialog.getByText('Read-only',{exact:true}).waitFor();
  assert.equal(await wordInput.count(),0);
  await dictionaryWords.getByText('plasmonics',{exact:true}).waitFor();
  assert.equal(await dictionaryWords.getByText('quasifibril',{exact:true}).count(),0);
  assert.deepEqual(dictionaryMutations,[
    {id:'paper',method:'POST',word:'photoisomer'}, {id:'paper',method:'DELETE',word:'photoisomer'}
  ]);
  await dictionaryDialog.getByRole('button',{name:'Close',exact:true}).click();
  await page.setViewportSize({width:390,height:844});
  await page.evaluate(() => window.writingCompact.set(true));
  await projectMore.press('Enter');
  await page.getByRole('menuitem',{name:'Dictionary',exact:true}).press('Enter');
  await dictionaryDialog.waitFor();
  await page.waitForFunction(() => document.activeElement?.closest('[aria-labelledby="writing-dictionary-title"]'));
  const modal = await dictionaryDialog.locator('> div').boundingBox();
  assert.ok(modal.x >= 0 && modal.x + modal.width <= 390);
  await page.keyboard.press('Escape');
  await dictionaryDialog.waitFor({state:'hidden'});
  await projectMore.waitFor();
  projectListUnavailable = true;
  const nextReaderContent = 'The owner saved a second update.';
  noCollaboratorProject.files = noCollaboratorProject.files.map(file =>
    file.path === 'main.tex' ? {...file,content:nextReaderContent,revision:3} : file);
  await page.evaluate(() => window.writingInvitationEvent({invitation_id:'viewer-access-change'}));
  await editor.getByText(nextReaderContent,{exact:true}).waitFor();
  assert.equal(await editor.getAttribute('contenteditable'),'false');
  assert.equal(viewerCollaborationConnections,0);

  viewerRemoved = true;
  assert.ok(presenceSocket.url().endsWith('/no-collaborators/presence'));
  await presenceSocket.close({code:4403});
  await projectMore.waitFor({state:'hidden'});
  assert.equal(await editor.count(),0);
  assert.equal(await projectButton(noCollaboratorProject.title).count(),0);
  assert.deepEqual(viewerWrites,[]);
  assert.deepEqual(errors,[]);
  console.log('PASS: writing tabs and toolbar, version history, scoped dictionary management, personal clipboard paste, desktop and compact SyncTeX, PDF and file downloads, cache recovery, storage breakdown, Trash lifecycle, annotations, AI conversation drafts, KaTeX preview, file sorting, online avatars, collaborator list, invitations, and moving projects');
} finally {
  await browser.close();
}
