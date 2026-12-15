/** Keyless Svelte surface regression. No server, runtime, model request, or production data. */
import fs from 'node:fs';
import path from 'node:path';
import assert from 'node:assert/strict';
import { createRequire } from 'node:module';
import { pathToFileURL, fileURLToPath } from 'node:url';
import { launchChromium } from './chromium.mjs';
const repo = fileURLToPath(new URL('../../../', import.meta.url));
const require = createRequire(path.join(repo,'package.json'));
const { build } = require('esbuild');
const { preprocess, compile } = require('svelte/compiler');
const { vitePreprocess } = await import(pathToFileURL(path.join(repo,'node_modules/@sveltejs/vite-plugin-svelte/src/index.js')));
const mocks = {
 '$lib/stores': `import {writable} from 'svelte/store'; export const settings=writable({}),theme=writable('light'),showSkillMarket=writable(false),showSettings=writable(false),folders=writable([]),user=writable({id:'test-user'}),chatId=writable(''),chats=writable([]),config=writable({default_models:'test-model'}),models=writable([{id:'test-model',info:{id:'test-model'},urlIdx:0}]),modelCatalogStatus=writable('ready'),showSidebar=writable(false),WEBUI_NAME=writable('Test'),banners=writable([]),socket=writable(null),showControls=writable(false),currentChatPage=writable(1),mobile=writable(false),chatTitle=writable(''),chatTitleUpdates=writable({}),chatAttention=writable({}),chatUpdatedAtUpdates=writable({}),activeChatIds=writable(new Set()),tags=writable([]),showArtifacts=writable(false),selectedFolder=writable(null),pendingSkillDraft=writable(null),pinnedChats=writable([]),showSearch=writable(false),showArchivedChats=writable(false),scrollPaginationEnabled=writable(false),isApp=writable(false),sidebarWidth=writable(260); export const refreshFolderChatLists=async()=>{},registerFolderRefreshHandler=()=>()=>{};`,
 '$lib/constants': `export const WEBUI_API_BASE_URL='/api/v1', WEBUI_BASE_URL='', WEBUI_BUILD_HASH='test', PASTED_TEXT_CHARACTER_LIMIT=512;`,
 '$lib/utils/uiSettings': 'export const saveUISettings=async()=>true;',
 '$lib/utils/dshOfficePreviewBridge': 'export const createDshOfficePreviewBridge=()=>({clear(){},handle(){},readDocx(){},readPptx(){}});',
 '$lib/utils/chatState': 'export {isLocatedPastLoaded,withLocatedChat,withChatRecency} from "./src/lib/utils/chatState.ts";export const applyChatUpdatedAt=()=>{},watchChatState=()=>{},reconcileChatStates=()=>{};',
 '$lib/apis/chats': 'export const CHAT_FOLDER_MOVED_EVENT="wangh:chat-folder-moved"; export const getChatById=async()=>null,getChatList=async()=>{window.chatListRequests=(window.chatListRequests??0)+1;return window.chatListFixture?window.chatListFixture():[]},getPinnedChatList=async()=>window.pinnedListFixture?window.pinnedListFixture():[],getAllTags=async()=>[],getChatStates=async()=>[],getChatLocation=async()=>null,toggleChatPinnedStatusById=async()=>null,updateChatFolderIdById=async()=>null,importChats=async()=>[],getChatsByFolderId=async()=>[],getChatListPageByFolderId=async(_token,id)=>{window.folderListRequests=(window.folderListRequests??0)+1;return window.folderListFixture?window.folderListFixture(id):{chats:[],has_more:false}},openNativeChat=async(...args)=>{window.historyOpenRequests=(window.historyOpenRequests??0)+1;if(window.openNativeChatFixture)return window.openNativeChatFixture(...args);throw new Error("No history RPC expected")};',
 '$lib/apis/folders': `import {get} from 'svelte/store';import {folders} from '$lib/stores';export const getFolders=async()=>get(folders),createNewFolder=async()=>null,deleteFolderById=async()=>null,updateFolderIsExpandedById=async()=>null,updateFolderById=async()=>null,getFolderById=async()=>null;`,
 '$lib/apis/configs': 'export const getBanners=async()=>[],hasLoadedBanners=()=>false,markBannersLoaded=()=>{};',
 '$app/stores': `import {writable} from 'svelte/store'; export const page=writable({url:new URL('https://surface.invalid/')});`,
 '$app/navigation': `import {page} from '$app/stores'; export const goto=async url=>{(window.routeChanges??=[]).push(url);const next=new URL(url,window.origin);if(window.chatComponent)window.chatComponent.$set({chatIdProp:next.pathname.startsWith('/c/')?decodeURIComponent(next.pathname.slice(3)):''});page.set({url:next});}; export const replaceState=(url,state)=>page.set({url:new URL(url,window.origin),state});`,
 'svelte-sonner': 'export const toast={error(){},custom(_component,options){window.lastActionToast=options;},dismiss(){}};'
};
mocks['$lib/apis/chats'] += 'export {OpenNativeChatError} from "./src/lib/apis/chats/index.ts";export const archiveChatById=async()=>true,deleteChatById=async(_token,id)=>{(window.deletedChats??=[]).push(id);return true;},deleteAllChats=async()=>window.bulkDeleteFixture();';
mocks['$lib/stores'] += 'export const skillMarketSelection=writable(null);';
// Compile the real Svelte surface; unrelated modals and host services stay inert.
const bundle=await build({absWorkingDir:repo,write:false,bundle:true,platform:'browser',format:'iife',logLevel:'error',stdin:{resolveDir:repo,contents:`import Surface from './src/lib/components/chat/DshSurface.svelte'; import Chat from './src/lib/components/chat/Chat.svelte'; import Inspection from './src/lib/components/chat/DshConversationInspection.svelte'; import Sidebar from './src/lib/components/layout/Sidebar.svelte'; import {queueChatAction,deleteAllChatHistory} from './src/lib/utils/chatActions.ts'; import {tick} from 'svelte'; import {writable,get} from 'svelte/store'; import * as stores from '$lib/stores'; window.testSurface={Surface,Chat,Inspection,Sidebar,queueChatAction,deleteAllChatHistory,tick,writable,get,stores};`},plugins:[{name:'surface',setup(b){
 b.onResolve({filter:/.*/},args=>args.path in mocks?{path:args.path,namespace:'mocks'}:undefined);
 b.onLoad({filter:/.*/,namespace:'mocks'},args=>({contents:mocks[args.path],resolveDir:repo}));
 b.onResolve({filter:/\.svelte$/},args=>{
  const resolved=args.path.startsWith('$lib/')?path.join(repo,'src/lib',args.path.slice(5)):path.resolve(args.resolveDir,args.path);
  return {path:resolved};
 });
 b.onLoad({filter:/\.svelte$/},async args=>{
  let source=['Chat.svelte','DshSurface.svelte','DshConversationInspection.svelte','Folders.svelte','RecursiveFolder.svelte'].includes(path.basename(args.path))||args.path===path.join(repo,'src/lib/components/layout/Sidebar.svelte')?fs.readFileSync(args.path,'utf8'):'';
  if(args.path===path.join(repo,'src/lib/components/layout/Sidebar/ChatItem.svelte'))source='<script>export let id;export let title;</script><div data-chat-id={id}>{title}</div>';
  if(args.path===path.join(repo,'src/lib/components/common/Folder.svelte')||args.path===path.join(repo,'src/lib/components/common/Collapsible.svelte'))source='<script>export let open=false;export let name="";</script><div data-folder-name={name}><slot/><slot name="content"/></div>';
  const prepared=await preprocess(source,vitePreprocess(),{filename:args.path});
  return {contents:compile(prepared.code,{filename:args.path,generate:'client',css:'injected',compatibility:{componentApi:4}}).js.code,resolveDir:path.dirname(args.path)};
 });
}}]});
const browser=await launchChromium();
try {
 const page=await browser.newPage();
 await page.addInitScript(() => {
  window.waitForFixtureFrame = async (frame) => {
   const target = frame.src;
   if (!target || target === 'about:blank') throw new Error('Fixture iframe has no target URL');
   const limit = performance.now() + 5000;
   do {
    const doc = frame.contentDocument;
    if (doc?.URL === target && doc.readyState === 'complete' && doc.body) return doc;
    await new Promise(resolve => setTimeout(resolve, 16));
   } while (frame.isConnected && performance.now() < limit);
   throw new Error(`Fixture iframe did not load ${target}`);
  };
 });
 const waitForFrame = (name) => page.evaluate(name =>
  window.waitForFixtureFrame(name ? window[name] : document.querySelector('iframe')).then(() => undefined), name);
 const errors=[]; page.on('pageerror',e=>errors.push(e.message));
 await page.route('**/*',route=>route.fulfill({status:200,contentType:'text/html',body:'<!doctype html><html><body></body></html>'}));
 await page.goto('https://surface.invalid/');
 await page.addStyleTag({content:'.invisible { visibility: hidden; }'});
 await page.addScriptTag({content:bundle.outputFiles[0].text});
 await page.evaluate(async () => {
  const {Surface,tick,writable}=window.testSurface;
  const opened=[];
  const component=new Surface({target:document.body,props:{chatId:'draft-writing',modelId:'test-model',
   onOpenFile:(path,line,root)=>opened.push({path,line,root})},context:new Map([['i18n',writable({t:x=>x,language:'en'})]])});
  await tick();
  const frame=document.querySelector('iframe');
  await window.waitForFixtureFrame(frame);
  const sent=[];frame.contentWindow.postMessage=message=>sent.push(message);
  const post=(type,sessionId,extra={})=>window.dispatchEvent(new MessageEvent('message',{
   origin:window.origin,source:frame.contentWindow,data:{type,sessionId,...extra}}));
  post('wangh:dsh:runtime-state','writing-session',{ready:true});
  post('wangh:dsh:ready','writing-session',{workspaceRoot:'/writing'});
  await tick();
  post('wangh:dsh:preferences-request','writing-session');
  if(!sent.some(message=>message.type==='wangh:dsh:preferences'&&message.openFilesInHost))throw new Error('Editor file navigation not enabled');
  post('wangh:dsh:file-preview','writing-session',{path:'./main.tex',line:42});
  post('wangh:dsh:file-preview','old-session',{path:'./other.tex',line:9});
  await tick();
  if(JSON.stringify(opened)!==JSON.stringify([{path:'./main.tex',line:42,root:'/writing'}]))throw new Error('File line and workspace root not delivered to writing editor');
  component.$destroy();await tick();
 });
 const before=await page.evaluate(async()=>{
  const {Surface,tick,writable}=window.testSurface;
  window.component=new Surface({target:document.body,props:{chatId:'draft-old',modelId:'test-model',locale:'en'},context:new Map([['i18n',writable({t:x=>x,language:'en'})]])});
  await tick();
  window.oldFrame=document.querySelector('iframe');
  window.oldWindow=window.oldFrame.contentWindow;
  const initial=window.oldFrame.getAttribute('src');
  window.component.$set({chatId:'draft-new'}); await tick(); await tick();
  return {initial,next:document.querySelector('iframe').getAttribute('src'),newFrame:window.oldFrame!==document.querySelector('iframe'),busy:document.querySelector('section').getAttribute('aria-busy')};
 });

 assert.match(before.next,/chats\/draft-new\//,'switching while first draft loads must not wait for old runtime');
 assert.equal(before.newFrame,true,'replaced loading documents must not accept queued messages from the old iframe');
 const corrected=await page.evaluate(async()=>{
  const {tick}=window.testSurface;
  const currentFrame=document.querySelector('iframe');
  window.oldFrame=currentFrame; window.oldWindow=currentFrame.contentWindow;
  window.component.$set({modelId:'valid-model'}); await tick(); await tick();
  return {source:document.querySelector('iframe').getAttribute('src'),replaced:currentFrame!==document.querySelector('iframe')};
 });
 assert.match(corrected.source,/model=valid-model/); assert.equal(corrected.replaced,true);
 const after=await page.evaluate(async()=>{
  const {tick}=window.testSurface;
  const currentFrame=document.querySelector('iframe');
  const post=(type,sessionId,source,extra={})=>window.dispatchEvent(new MessageEvent('message',{origin:window.origin,source,data:{type,sessionId,...extra}}));
  post('wangh:dsh:runtime-state','old-session',window.oldWindow,{ready:true});
  post('wangh:dsh:ready','old-session',window.oldWindow,{workspaceRoot:'/old'}); await tick();
  const staleBusy=document.querySelector('section').getAttribute('aria-busy');
  post('wangh:dsh:runtime-state','new-session',currentFrame.contentWindow,{ready:true});
  post('wangh:dsh:ready','new-session',currentFrame.contentWindow,{workspaceRoot:'/new'}); await tick();
  const ready=document.querySelector('section').getAttribute('aria-busy');
  const source=currentFrame.getAttribute('src');
  window.component.$set({modelId:'other-model',locale:'zh-CN'}); await tick();
  const resident=currentFrame===document.querySelector('iframe')&&source===currentFrame.getAttribute('src');
  window.component.$set({chatId:'history-chat',workspaceBinding:{chatId:'history-chat',sessionId:'history-session',root:'/history',projectId:null,folderId:null}}); await tick(); await tick();
  const historyResident=currentFrame===document.querySelector('iframe')&&source===currentFrame.getAttribute('src');
  const historyBusy=document.querySelector('section').getAttribute('aria-busy');
  window.component.$destroy();
  return {staleBusy,ready,resident,historyResident,historyBusy};
 });

 assert.equal(after.staleBusy,'true'); assert.equal(after.ready,'false'); assert.equal(after.resident,true); assert.equal(after.historyResident,true); assert.equal(after.historyBusy,'true'); assert.deepEqual(errors,[]);
 console.log('PASS: cold navigation, corrected model, stale messages, resident model/locale/history changes');

 await page.evaluate(async()=>{
  const {Surface,tick,writable}=window.testSurface;
  window.recoveryComponent=new Surface({target:document.body,props:{chatId:'recovery-a',modelId:'test-model',locale:'en'},context:new Map([['i18n',writable({t:x=>x,language:'en'})]])});
  await tick();window.recoveryFrame=document.querySelector('iframe');
 });
 await waitForFrame('recoveryFrame');
 const recovery=await page.evaluate(async()=>{
  const {tick}=window.testSurface;
  const component=window.recoveryComponent,frame=window.recoveryFrame;
  const post=(type,sessionId,extra={})=>window.dispatchEvent(new MessageEvent('message',{origin:window.origin,source:frame.contentWindow,data:{type,sessionId,...extra}}));
  const settle=async()=>{for(let i=0;i<5;i++){await Promise.resolve();await tick();}};
  post('wangh:dsh:runtime-state','session-a',{ready:true});
  post('wangh:dsh:ready','session-a',{workspaceRoot:'/a'});await settle();
  frame.contentDocument.body.innerHTML='<textarea id="recovery-draft">Preserve recovery draft</textarea>';
  frame.contentWindow.unsentFiles=[new File(['keep'],'recovery.txt')];
  const files=frame.contentWindow.unsentFiles;
  const sent=[];frame.contentWindow.postMessage=message=>sent.push(message);
  const target=async id=>{
   component.$set({chatId:`recovery-${id}`,workspaceBinding:{chatId:`recovery-${id}`,sessionId:`session-${id}`,root:`/${id}`,projectId:null,folderId:null}});await settle();
   return sent.filter(message=>message.type==='wangh:dsh:chat-rebind').at(-1);
  };
  const ack=async(request,extra={})=>{post('wangh:dsh:chat-rebound',request.sessionId,{requestId:request.requestId,workspaceRoot:request.workspaceRoot,...extra});await settle();};
  const unavailable=()=>!!document.querySelector('.surface-error');
  const ready=()=>document.querySelector('section').getAttribute('aria-busy')==='false'&&!unavailable();
  const first=await target('b');await ack(first,{error:'temporary failure'});
  const failureVisible=unavailable();
  await ack(first,{workspaceRoot:'/wrong-root'});post('wangh:dsh:chat-rebound','wrong-session',{requestId:first.requestId,workspaceRoot:'/b'});await settle();
  const wrongScopeRejected=unavailable();
  post('wangh:dsh:runtime-state','session-b',{ready:true});await ack(first);
  const automaticallyRecovered=ready();
  const stale=await target('c');await ack(stale,{error:'temporary failure'});
  const latest=await target('d');await ack(stale);
  const staleTargetRejected=document.querySelector('section').getAttribute('aria-busy')==='true';
  await ack(latest);
  const latestReady=ready();
  const failed=await target('e');await ack(failed,{error:'temporary failure'});
  document.querySelector('.surface-error button').click();await settle();
  const retry=sent.filter(message=>message.type==='wangh:dsh:chat-rebind').at(-1);
  await ack(failed);
  const retryOwnsRequest=retry.requestId!==failed.requestId&&document.querySelector('section').getAttribute('aria-busy')==='true';
  await ack(retry);
  const retried=ready();
  const health=await target('f'),fetch=window.fetch;
  window.fetch=async()=>({ok:false,status:503});
  window.dispatchEvent(new Event('wangh:connection-error'));await settle();
  const healthFailureVisible=unavailable();window.fetch=fetch;
  await ack(health);
  const result={failureVisible,wrongScopeRejected,automaticallyRecovered,staleTargetRejected,latestReady,retryOwnsRequest,retried,healthFailureVisible,healthRecovered:ready(),
   resident:frame===document.querySelector('iframe'),draft:frame.contentDocument.querySelector('#recovery-draft').value==='Preserve recovery draft',files:frame.contentWindow.unsentFiles===files};
  component.$destroy();return result;
 });
 for(const [scenario,passed] of Object.entries(recovery))assert.equal(passed,true,`resident recovery: ${scenario}`);
 assert.deepEqual(errors,[]);
 console.log('PASS: resident target error/health failure recovery ACK, scope/stale target rejection, explicit Retry ownership, unsent text/files');

 await page.evaluate(async()=>{
  const {Surface,tick,writable}=window.testSurface;
  window.workspaceCallbacks=[];
  window.workspaceComponent=new Surface({target:document.body,props:{chatId:'draft-stable',modelId:'test-model',locale:'en',onWorkspaceBound:value=>window.workspaceCallbacks.push(value)},context:new Map([['i18n',writable({t:x=>x,language:'en'})]])});
  await tick(); window.workspaceFrame=document.querySelector('iframe');
 });
 await waitForFrame('workspaceFrame');
 const workspace=await page.evaluate(async()=>{
  const {tick}=window.testSurface;
  const frame=window.workspaceFrame, source=frame.getAttribute('src');
  const content=frame.contentDocument;
  content.body.innerHTML='<textarea id="unsent">Keep this draft</textarea>';
  frame.contentWindow.unsentFiles=[new File(['keep'],'unsent.txt')];
  const files=frame.contentWindow.unsentFiles;
  const post=(type,sessionId,extra={})=>window.dispatchEvent(new MessageEvent('message',{origin:window.origin,source:frame.contentWindow,data:{type,sessionId,...extra}}));
  post('wangh:dsh:runtime-state','native-default',{ready:true});
  post('wangh:dsh:ready','native-default',{workspaceRoot:'/default'}); await tick();
  const sent=[]; frame.contentWindow.postMessage=message=>sent.push(message);
  const binding=folderId=>({chatId:'draft-stable',sessionId:`native-${folderId??'default'}`,root:`/${folderId??'default'}`,projectId:null,folderId,locked:false,chatPath:'/',folders:[]});
  const select=async folderId=>{
   const next=binding(folderId);
   window.workspaceComponent.$set({folderId,workspaceBinding:next}); await tick();
   window.dispatchEvent(new CustomEvent('wangh:workspace-bound',{detail:next})); await tick();
  };
  const fetch=window.fetch;
  let workspaceGets=0;
  window.fetch=(...args)=>{ if(String(args[0]).includes('/_wangh/workspace')) workspaceGets++; return fetch(...args); };
  await select('folder-a'); await select('folder-a');
  const first=sent.filter(message=>message.type==='wangh:dsh:chat-rebind');
  const visibleDuringRebind=!frame.classList.contains('invisible')&&!document.querySelector('.surface-progress');
  await select('folder-b'); await select(null);
  const serialBeforeAck=sent.filter(message=>message.type==='wangh:dsh:chat-rebind').length;
  post('wangh:dsh:chat-rebound',first[0]?.sessionId,{requestId:first[0]?.requestId,workspaceRoot:first[0]?.workspaceRoot}); await tick(); await tick();
  const changes=sent.filter(message=>message.type==='wangh:dsh:chat-rebind');
  const latest=changes.at(-1);
  post('wangh:dsh:chat-rebound',latest?.sessionId,{requestId:latest?.requestId,workspaceRoot:latest?.workspaceRoot}); await tick();
  await select(null);
  window.fetch=fetch;
  const result={firstCount:first.length,serialBeforeAck,total:sent.filter(message=>message.type==='wangh:dsh:chat-rebind').length,latest:latest?.workspace.folderId,
   visibleDuringRebind,resident:frame===document.querySelector('iframe')&&source===frame.getAttribute('src'),
   draft:frame.contentDocument.querySelector('#unsent').value,attachments:frame.contentWindow.unsentFiles===files&&files[0].name==='unsent.txt',
   ready:document.querySelector('section').getAttribute('aria-busy')==='false',callbacks:window.workspaceCallbacks.length,workspaceGets};
  window.workspaceComponent.$destroy(); return result;
 });
 assert.deepEqual(workspace,{firstCount:1,serialBeforeAck:1,total:2,latest:null,visibleDuringRebind:true,resident:true,draft:'Keep this draft',attachments:true,ready:true,callbacks:0,workspaceGets:0});
 assert.deepEqual(errors,[]);
 console.log('PASS: same-draft folder deduplication, latest queued folder, visible resident editor, unsent text/files, no duplicate workspace GET');

 await page.evaluate(async()=>{
  const {Chat,tick,writable,stores}=window.testSurface;
  stores.folders.set([{id:'folder-a',name:'A'},{id:'folder-b',name:'B'},{id:'folder-c',name:'C'}]);
  window.chatComponent=new Chat({target:document.body,context:new Map([['i18n',writable({t:x=>x,language:'en'})]])});
  await tick(); await tick();
 });
 await waitForFrame();
 const chat=await page.evaluate(async()=>{
  const {tick,get,stores}=window.testSurface;
  const frame=document.querySelector('iframe'),source=frame.getAttribute('src');
  const id=decodeURIComponent(new URL(source,window.origin).pathname.split('/chats/')[1].split('/')[0]);
  const homeKey='wangh:dsh:home-draft:test-user';
  const post=(type,sessionId,extra={})=>window.dispatchEvent(new MessageEvent('message',{origin:window.origin,source:frame.contentWindow,data:{type,sessionId,...extra}}));
  post('wangh:dsh:runtime-state','native-default',{ready:true});
  post('wangh:dsh:ready','native-default',{workspaceRoot:'/default'}); await tick();
  frame.contentDocument.body.innerHTML='<textarea id="draft">Existing text</textarea>';
  frame.contentWindow.files=[new File(['keep'],'attachment.txt')];
  const files=frame.contentWindow.files;
  const sent=[]; frame.contentWindow.postMessage=message=>sent.push(message);
  const fetch=window.fetch, requests=[];
  const binding=(chatId,folderId)=>({chatId,sessionId:`native-${folderId??'default'}`,root:`/${folderId??'default'}`,projectId:null,folderId,locked:false,chatPath:'/',folders:[]});
  window.fetch=(url,options={})=>{
   if(!String(url).includes('/_wangh/workspace'))return fetch(url,options);
   const chatId=decodeURIComponent(new URL(url,window.origin).pathname.split('/chats/')[1].split('/')[0]);
   if(options.method!=='PUT')return Promise.resolve({ok:true,status:200,json:async()=>binding(chatId,'folder-c')});
   return new Promise(resolve=>requests.push({chatId,folderId:JSON.parse(options.body).folderId,signal:options.signal,resolve:()=>resolve({ok:true,status:200,json:async()=>binding(chatId,JSON.parse(options.body).folderId)})}));
  };
  const settle=async()=>{for(let i=0;i<5;i++){await Promise.resolve();await tick();}};
  const choose=async folderId=>{const folder=get(stores.folders).find(folder=>folder.id===folderId);stores.selectedFolder.set(folder);window.dispatchEvent(new CustomEvent('wangh:folder-selected',{detail:{folderId,folder}}));await settle();};
  const ack=async()=>{const request=sent.filter(message=>message.type==='wangh:dsh:chat-rebind').at(-1);post('wangh:dsh:chat-rebound',request.sessionId,{requestId:request.requestId,workspaceRoot:request.workspaceRoot});await settle();};
  await choose('folder-a'); await choose('folder-a'); await choose('folder-b');
  const serial=requests.length===1;
  requests[0].resolve();await settle();requests[1].resolve();await settle();await ack();
  const stableDraft=requests.slice(0,2).every(request=>request.chatId===id)&&sessionStorage.getItem(homeKey)===id&&get(stores.chatId)==='';
  const oneRebind=sent.filter(message=>message.type==='wangh:dsh:chat-rebind').length===1;
  post('wangh:dsh:runtime-state','native-folder-b',{ready:false,error:'Unavailable'});await settle();
  await choose('folder-a');requests[2].resolve();await settle();await ack();
  const errorPreservesDraft=requests[2].chatId===id&&sessionStorage.getItem(homeKey)===id&&!document.querySelector('[role="alert"]');
  const resident=frame===document.querySelector('iframe')&&source===frame.getAttribute('src');
  const preserved=frame.contentDocument.querySelector('#draft').value==='Existing text'&&frame.contentWindow.files===files;
  await choose('folder-c');
  const beforeAdmission=sent.filter(message=>message.type==='wangh:dsh:chat-rebind').length;
  post('wangh:dsh:prompt-accepted','native-folder-a');await settle();
  requests[3].resolve();await settle();
  const admissionRetiresBind=requests[3].signal.aborted&&get(stores.chatId)===id&&sessionStorage.getItem(homeKey)===null&&sent.filter(message=>message.type==='wangh:dsh:chat-rebind').length===beforeAdmission;
  await choose('folder-c');await settle();
  const historyKeepsConversation=requests.length===4&&get(stores.chatId)===id&&sessionStorage.getItem(homeKey)===null;
  const noReload=frame===document.querySelector('iframe')&&source===frame.getAttribute('src');
  window.fetch=fetch;window.chatComponent.$destroy();delete window.chatComponent;
  return {serial,stableDraft,oneRebind,errorPreservesDraft,resident,preserved,admissionRetiresBind,historyKeepsConversation,noReload};
 });
 for(const [scenario,passed] of Object.entries(chat))assert.equal(passed,true,`chat folder lifecycle: ${scenario}`);
 assert.deepEqual(errors,[]);
 console.log('PASS: real Chat folder selection serial/latest/draft identity, error recovery, prompt admission boundary, preserved history behavior');

 await page.evaluate(async()=>{
  const {Chat,tick,writable}=window.testSurface;
  window.historyOpenRequests=0;
  window.openNativeChatFixture=async(_token,id)=>({id,title:'Edited conversation',chat:{models:['test-model']},workspace:{chatId:id,sessionId:'edit-source',root:'/edit-workspace',projectId:null,folderId:null,locked:true,chatPath:`/c/${id}`,folders:[]}});
  window.chatComponent=new Chat({target:document.body,props:{chatIdProp:'edited-chat'},context:new Map([['i18n',writable({t:x=>x,language:'en'})]])});
  for(let i=0;i<5;i++){await Promise.resolve();await tick();}
  window.editFrame=document.querySelector('iframe');
 });
 await waitForFrame('editFrame');
 const edit=await page.evaluate(async()=>{
  const {tick,get,stores}=window.testSurface;
  const frame=window.editFrame,source=frame.getAttribute('src'),resident=frame.contentWindow;
  const settle=async()=>{for(let i=0;i<5;i++){await Promise.resolve();await tick();}};
  const post=(type,sessionId,extra={})=>window.dispatchEvent(new MessageEvent('message',{origin:window.origin,source:resident,data:{type,sessionId,...extra}}));
  post('wangh:dsh:runtime-state','edit-source',{ready:true});
  post('wangh:dsh:ready','edit-source',{workspaceRoot:'/edit-workspace'});await settle();
  const files=resident.files=[new File(['keep'],'unsent.txt')];
  const sent=[];resident.postMessage=message=>sent.push(message);
  const fetch=window.fetch;let workspaceGets=0;
  window.fetch=(...args)=>{if(String(args[0]).includes('/_wangh/workspace'))workspaceGets++;return fetch(...args);};
  window.routeChanges=[];
  const binding={chatId:'edited-chat',sessionId:'edit-replacement',root:'/edit-workspace',projectId:null,folderId:null,locked:true,chatPath:'/c/edited-chat',folders:[]};
  window.dispatchEvent(new CustomEvent('wangh:workspace-bound',{detail:binding}));await settle();
  const request=sent.filter(message=>message.type==='wangh:dsh:chat-rebind').at(-1);
  // The native controller clears its main selection while reconnecting the replacement.
  frame.contentDocument.body.innerHTML='<div data-native-home>Home</div>';
  const homeCovered=getComputedStyle(frame).visibility==='hidden'&&frame.inert&&Boolean(document.querySelector('.surface-progress'));
  post('wangh:dsh:runtime-state','edit-replacement',{ready:true});
  post('wangh:dsh:prompt-accepted','edit-source');
  post('wangh:dsh:prompt-accepted','edit-replacement');
  post('wangh:dsh:chat-rebound','edit-source',{requestId:request.requestId,workspaceRoot:'/edit-workspace'});await settle();
  const waitsForReplacement=getComputedStyle(frame).visibility==='hidden'&&document.querySelector('[data-dsh-surface]').getAttribute('aria-busy')==='true';
  post('wangh:dsh:model-selected','edit-replacement',{modelId:'current-edit-model'});await settle();
  frame.contentDocument.body.innerHTML='<div data-edited-message>Revised prompt</div>';
  post('wangh:dsh:chat-rebound','edit-replacement',{requestId:request.requestId,workspaceRoot:'/edit-workspace'});await settle();
  post('wangh:dsh:prompt-accepted','edit-replacement');await settle();
  const ready=getComputedStyle(frame).visibility==='visible'&&!frame.inert&&!document.querySelector('.surface-progress')&&document.querySelector('[data-dsh-surface]').getAttribute('aria-busy')==='false';
  const result={homeCovered,waitsForReplacement,ready,resident:frame===document.querySelector('iframe')&&resident===frame.contentWindow&&source===frame.getAttribute('src'),
   retainedAttachments:resident.files===files,unchangedConversation:get(stores.chatId)==='edited-chat',noNavigation:window.routeChanges.length===0,
   oneHistoryOpen:window.historyOpenRequests===1,oneRebind:sent.filter(message=>message.type==='wangh:dsh:chat-rebind').length===1,noWorkspaceFetch:workspaceGets===0,
   currentModel:JSON.parse(sessionStorage.selectedModels)[0]==='current-edit-model'};
  window.fetch=fetch;window.chatComponent.$destroy();delete window.chatComponent;return result;
 });
 for(const [scenario,passed] of Object.entries(edit))assert.equal(passed,true,`edited conversation lifecycle: ${scenario}`);
 assert.deepEqual(errors,[]);
 console.log('PASS: edited conversation hides native home until replacement ACK, ignores stale messages, retains frame/files, no route change or extra request');

 await page.evaluate(async()=>{
  const {Chat,tick,writable}=window.testSurface;
  window.historyOpenRequests=0;
  window.openNativeChatFixture=async(_token,id)=>({id,title:'Edited conversation',chat:{models:['test-model']},workspace:{chatId:id,sessionId:'edit-source',root:'/edit-workspace',projectId:null,folderId:null,locked:true,chatPath:`/c/${id}`,folders:[]}});
  window.chatComponent=new Chat({target:document.body,props:{chatIdProp:'edited-chat'},context:new Map([['i18n',writable({t:x=>x,language:'en'})]])});
  for(let i=0;i<5;i++){await Promise.resolve();await tick();}
  window.editFrame=document.querySelector('iframe');
 });
 await waitForFrame('editFrame');
 const heldEdit=await page.evaluate(async()=>{
  const {tick}=window.testSurface;
  const frame=window.editFrame,source=frame.getAttribute('src'),resident=frame.contentWindow;
  const settle=async()=>{for(let i=0;i<5;i++){await Promise.resolve();await tick();}};
  const post=(type,sessionId,extra={})=>window.dispatchEvent(new MessageEvent('message',{origin:window.origin,source:resident,data:{type,sessionId,...extra}}));
  post('wangh:dsh:runtime-state','edit-source',{ready:true});
  post('wangh:dsh:ready','edit-source',{workspaceRoot:'/edit-workspace'});await settle();
  const sent=[];resident.postMessage=message=>sent.push(message);
  const binding={chatId:'edited-chat',sessionId:'edit-replacement',root:'/edit-workspace',projectId:null,folderId:null,locked:true,chatPath:'/c/edited-chat',folders:[]};
  // The native editor keeps the replaced view rendered and names it on the binding.
  window.dispatchEvent(new CustomEvent('wangh:workspace-bound',{detail:{...binding,replacesSessionId:'edit-source'}}));await settle();
  const request=sent.filter(message=>message.type==='wangh:dsh:chat-rebind').at(-1);
  const surface=document.querySelector('[data-dsh-surface]');
  const heldVisible=getComputedStyle(frame).visibility==='visible'&&frame.inert&&!document.querySelector('.surface-progress')&&surface.getAttribute('aria-busy')==='true';
  post('wangh:dsh:chat-rebound','edit-source',{requestId:request.requestId,workspaceRoot:'/edit-workspace'});await settle();
  const staleIgnored=frame.inert&&surface.getAttribute('aria-busy')==='true';
  post('wangh:dsh:chat-rebound','edit-replacement',{requestId:request.requestId,workspaceRoot:'/edit-workspace'});await settle();
  const ready=getComputedStyle(frame).visibility==='visible'&&!frame.inert&&!document.querySelector('.surface-progress')&&surface.getAttribute('aria-busy')==='false';
  const result={heldVisible,staleIgnored,ready,resident:frame===document.querySelector('iframe')&&resident===frame.contentWindow&&source===frame.getAttribute('src'),
   oneRebind:sent.filter(message=>message.type==='wangh:dsh:chat-rebind').length===1};
  window.chatComponent.$destroy();delete window.chatComponent;return result;
 });
 for(const [scenario,passed] of Object.entries(heldEdit))assert.equal(passed,true,`held edited conversation lifecycle: ${scenario}`);
 assert.deepEqual(errors,[]);
 console.log('PASS: announced edit replacement keeps the current view visible and inert until the replacement ACK');

 await page.evaluate(async()=>{
  const {Chat,tick,writable,stores}=window.testSurface;
  window.historyOpenRequests=0;
  window.openNativeChatFixture=async(_token,id)=>({id,title:'Existing history',chat:{models:['test-model']},workspace:{chatId:id,sessionId:'native-existing',root:'/execution-original',projectId:null,folderId:null,locked:true,chatPath:`/c/${id}`,folders:[]}});
  window.chatComponent=new Chat({target:document.body,props:{chatIdProp:'history-moved'},context:new Map([['i18n',writable({t:x=>x,language:'en'})]])});
  for(let i=0;i<5;i++){await Promise.resolve();await tick();}
  window.movedFrame=document.querySelector('iframe');
 });
 await waitForFrame('movedFrame');
 const moved=await page.evaluate(async()=>{
  const {tick,get,stores}=window.testSurface;
  const frame=window.movedFrame,source=frame.getAttribute('src');
  const settle=async()=>{for(let i=0;i<5;i++){await Promise.resolve();await tick();}};
  const post=(type,extra={})=>window.dispatchEvent(new MessageEvent('message',{origin:window.origin,source:frame.contentWindow,data:{type,sessionId:'native-existing',...extra}}));
  post('wangh:dsh:runtime-state',{ready:true});post('wangh:dsh:ready',{workspaceRoot:'/execution-original'});await settle();
  frame.contentDocument.body.innerHTML='<textarea id="history-draft">Do not lose this input</textarea>';
  const files=frame.contentWindow.files=[new File(['keep'],'existing-attachment.txt')];
  const sent=[];frame.contentWindow.postMessage=message=>sent.push(message);
  window.chatListRequests=0;
  const binding=folderId=>({chatId:'history-moved',sessionId:'native-existing',root:'/execution-original',projectId:null,folderId,locked:true,chatPath:'/c/history-moved',folders:[]});
  const move=async(folderId,chatId='history-moved',workspace=binding(folderId))=>{
   window.dispatchEvent(new CustomEvent('wangh:chat-folder-moved',{detail:{chat:{id:chatId,folder_id:folderId,workspace}}}));await settle();
  };
  await move('folder-a');await move('folder-b');await move('folder-b');
  const first=sent.filter(message=>message.type==='wangh:dsh:chat-rebind');
  const serial=first.length===1;
  post('wangh:dsh:chat-rebound',{requestId:first[0]?.requestId,workspaceRoot:'/execution-original'});await settle();
  const latest=sent.filter(message=>message.type==='wangh:dsh:chat-rebind').at(-1);
  post('wangh:dsh:chat-rebound',{requestId:latest?.requestId,workspaceRoot:'/execution-original'});await settle();
  const currentFolder=get(stores.selectedFolder)?.id==='folder-b'&&latest.workspace.folderId==='folder-b';
  const noNativeReplacement=latest.sessionId==='native-existing'&&latest.workspaceRoot==='/execution-original';
  const beforeIrrelevant=sent.length;
  await move('folder-c','other-chat');await move('folder-c','history-moved',{...binding('folder-c'),chatId:'other-chat'});
  const irrelevantIgnored=sent.length===beforeIrrelevant&&get(stores.selectedFolder)?.id==='folder-b';
  await move(null);
  const out=sent.filter(message=>message.type==='wangh:dsh:chat-rebind').at(-1);
  post('wangh:dsh:chat-rebound',{requestId:out?.requestId,workspaceRoot:'/execution-original'});await settle();
  const movedOut=get(stores.selectedFolder)===null&&out.workspace.folderId===null;
  const result={serial,currentFolder,noNativeReplacement,irrelevantIgnored,movedOut,
   resident:frame===document.querySelector('iframe')&&source===frame.getAttribute('src'),
   preserved:frame.contentDocument.querySelector('#history-draft').value==='Do not lose this input'&&frame.contentWindow.files===files,
   sameChat:get(stores.chatId)==='history-moved',historyOpenedOnce:window.historyOpenRequests===1,noListReload:window.chatListRequests===0};
  window.chatComponent.$destroy();delete window.chatComponent;return result;
 });
 for(const [scenario,passed] of Object.entries(moved))assert.equal(passed,true,`history move lifecycle: ${scenario}`);

 const openingMove=await page.evaluate(async()=>{
  const {Chat,tick,writable,get,stores}=window.testSurface;
  const settle=async()=>{for(let i=0;i<5;i++){await Promise.resolve();await tick();}};
  const saved=id=>({id,title:'History',chat:{models:['test-model']},workspace:{chatId:id,sessionId:`native-${id}`,root:'/execution-original',projectId:null,folderId:null,locked:true,chatPath:`/c/${id}`,folders:[]}});
  window.openNativeChatFixture=(_token,id)=>new Promise(resolve=>{window.resolveHistoryOpen=()=>resolve(saved(id));});
  window.chatComponent=new Chat({target:document.body,props:{chatIdProp:'slow-history'},context:new Map([['i18n',writable({t:x=>x,language:'en'})]])});await settle();
  const frame=document.querySelector('iframe'),source=frame?.getAttribute('src');
  const startedBeforeOpen=Boolean(frame)&&source.includes('slow-history');
  const move=async folderId=>{const chat={...saved('slow-history'),folder_id:folderId,workspace:{...saved('slow-history').workspace,folderId}};
   window.dispatchEvent(new CustomEvent('wangh:chat-folder-moved',{detail:{chat}}));await settle();};
  await move('folder-a');await move('folder-b');window.resolveHistoryOpen();await settle();
  await window.waitForFixtureFrame(frame);
  frame.contentWindow.__WANGH_WORKSPACE__=saved('slow-history').workspace;
  const sent=[];frame.contentWindow.postMessage=message=>sent.push(message);
  const post=(type,extra={})=>window.dispatchEvent(new MessageEvent('message',{origin:window.origin,source:frame.contentWindow,data:{type,sessionId:'native-slow-history',...extra}}));
  post('wangh:dsh:runtime-state',{ready:true});post('wangh:dsh:ready',{workspaceRoot:'/execution-original'});await settle();
  const requests=sent.filter(message=>message.type==='wangh:dsh:chat-rebind');
  const latestWins=get(stores.selectedFolder)?.id==='folder-b'&&get(stores.chatId)==='slow-history'&&requests.length===1&&requests[0].workspace.folderId==='folder-b';
  const retainedColdFrame=frame===document.querySelector('iframe')&&source===frame.getAttribute('src');
  post('wangh:dsh:chat-rebound',{requestId:requests[0]?.requestId,workspaceRoot:'/execution-original'});await settle();
  window.openNativeChatFixture=async(_token,id)=>saved(id);
  window.chatComponent.$set({chatIdProp:'next-history'});await settle();await move('folder-c');
  const navigationRetiresMove=get(stores.chatId)==='next-history'&&get(stores.selectedFolder)===null;
  window.chatComponent.$destroy();delete window.chatComponent;delete window.openNativeChatFixture;
  return {startedBeforeOpen,latestWins,retainedColdFrame,navigationRetiresMove};
 });
 for(const [scenario,passed] of Object.entries(openingMove))assert.equal(passed,true,`opening history move: ${scenario}`);
 assert.deepEqual(errors,[]);
 console.log('PASS: confirmed historical moves, latest pending binding, original native identity/cwd, resident input/files, opening/navigation races, no repeated history/list reload');

 const sidebarMove=await page.evaluate(async()=>{
  const {Sidebar,tick,writable,get,stores}=window.testSurface;
  const settle=async()=>{for(let i=0;i<8;i++){await Promise.resolve();await tick();}};
  const chat={id:'folder-chat',title:'Moved history',folder_id:'folder-a',pinned:false,archived:false,created_at:1,updated_at:10};
  const normal={...chat,id:'normal-chat',title:'Normal',folder_id:null};
  const pinned={...normal,id:'pinned-chat',title:'Pinned',pinned:true};
  stores.user.set({id:'test-user',role:'admin'});
  stores.config.set({default_models:'test-model',features:{enable_folders:true}});
  stores.folders.set([{id:'folder-a',name:'A',parent_id:null,is_expanded:true,chat_count:1,updated_at:1},{id:'folder-b',name:'B',parent_id:null,is_expanded:true,chat_count:1,updated_at:1}]);
  const library={...chat,id:'library-chat',title:'Saved Library conversation',folder_id:'hidden-library'};
  window.chatListFixture=()=>[chat,normal,library];window.pinnedListFixture=()=>[pinned];
  window.folderListFixture=id=>id==='folder-a'?{chats:[chat],has_more:false}:new Promise(resolve=>{window.resolveFolderB=()=>resolve({chats:[],has_more:false});});
  localStorage.token='test-token';localStorage.sidebar='true';window.chatListRequests=0;window.folderListRequests=0;
  const component=new Sidebar({target:document.body,context:new Map([['i18n',writable({t:x=>x,language:'en'})]])});await settle();
  const entry=(folderId,id)=>document.querySelector(`[data-sidebar-directory="${folderId}"] [data-chat-id="${id}"]`);
  const historyRow=id=>document.querySelector(`[data-folder-name="Chats"] [data-chat-id="${id}"]`);
  const initiallyVisibleInHistory=!!historyRow(chat.id)&&!!historyRow(library.id)&&!historyRow(pinned.id);
  const initialChats=window.chatListRequests,initialFolders=window.folderListRequests;
  const move=(item,folderId)=>window.dispatchEvent(new CustomEvent('wangh:chat-folder-moved',{detail:{chat:{...item,folder_id:folderId,pinned:false}}}));
  move(chat,'folder-b');move(chat,'folder-a');move(chat,'folder-b');await settle();
  window.resolveFolderB();await settle();
  const latestFolderAndHistory=!entry('folder-a',chat.id)&&!!entry('folder-b',chat.id)&&!!historyRow(chat.id)&&document.querySelectorAll(`[data-chat-id="${chat.id}"]`).length===2;
  const cachedNoReload=window.chatListRequests===initialChats&&window.folderListRequests===initialFolders;
  window.chatListFixture=()=>new Promise(resolve=>{window.resolveNormalList=()=>resolve([chat,normal,library]);});
  window.pinnedListFixture=()=>new Promise(resolve=>{window.resolvePinnedList=()=>resolve([pinned]);});
  stores.showSidebar.set(false);await settle();stores.showSidebar.set(true);await settle();
  const freshReopenNoReload=window.chatListRequests===initialChats;
  stores.showSidebar.set(false);await settle();
  const now=Date.now;
  try{Date.now=()=>now()+60_001;stores.showSidebar.set(true);await settle();}finally{Date.now=now;}
  const beforeMoves=window.chatListRequests;
  move(chat,null);move(pinned,'folder-b');await settle();
  window.resolveNormalList();window.resolvePinnedList();await settle();
  const movedOutSurvivesOldList=get(stores.chats).filter(item=>item.id===chat.id&&item.folder_id===null).length===1&&!entry('folder-b',chat.id)&&!!historyRow(chat.id);
  const unpinnedSurvivesOldList=get(stores.pinnedChats).length===0&&!!entry('folder-b',pinned.id)&&!!historyRow(pinned.id);
  const noExtraLists=window.chatListRequests===beforeMoves&&window.folderListRequests===initialFolders;
  component.$destroy();stores.showSidebar.set(false);localStorage.sidebar='false';
  delete window.chatListFixture;delete window.pinnedListFixture;delete window.folderListFixture;
  return {initiallyVisibleInHistory,latestFolderAndHistory,cachedNoReload,freshReopenNoReload,movedOutSurvivesOldList,unpinnedSurvivesOldList,noExtraLists};
 });
 for(const [scenario,passed] of Object.entries(sidebarMove))assert.equal(passed,true,`sidebar move lifecycle: ${scenario}`);
 assert.deepEqual(errors,[]);
 console.log('PASS: saved folder and Library conversations in history, latest folder moves, pending list responses, no repeated list fetch');

 const deletionContext=await browser.newContext();
 try {
  await deletionContext.route('**/*',route=>route.fulfill({status:200,contentType:'text/html',body:'<!doctype html><html><body></body></html>'}));
  const tabs=await Promise.all([deletionContext.newPage(),deletionContext.newPage()]);
  await Promise.all(tabs.map(async tab=>{
   tab.on('pageerror',error=>errors.push(error.message));
   await tab.goto('https://surface.invalid/c/delete-history');
   await tab.addScriptTag({content:bundle.outputFiles[0].text});
   await tab.evaluate(()=>{
    const {Sidebar,Chat,writable,stores}=window.testSurface;
    const context=new Map([['i18n',writable({t:x=>x,language:'en'})]]);
    const history={id:'delete-history',title:'History',pinned:false,archived:false,folder_id:'delete-folder',updated_at:1,created_at:1};
    const pinned={...history,id:'delete-pinned',pinned:true,folder_id:null};
    localStorage.token='test-token';localStorage.sidebar='true';
    stores.config.set({default_models:'test-model',features:{enable_folders:true}});
    stores.folders.set([{id:'delete-folder',name:'History',parent_id:null,is_expanded:true,chat_count:1,updated_at:1}]);
    window.folderListFixture=()=>({chats:[history],has_more:false});
    window.pinnedListFixture=()=>[pinned];
    window.openNativeChatFixture=async(_token,id)=>({
     id,title:history.title,chat:{models:['test-model']},
     workspace:{chatId:id,sessionId:'native-delete-history',root:'/history',projectId:null,folderId:history.folder_id,locked:true,chatPath:`/c/${id}`,folders:[]}
    });
    window.sidebar=new Sidebar({target:document.body,context});
    window.chatComponent=new Chat({target:document.body,props:{chatIdProp:history.id},context});
   });
   await tab.waitForFunction(()=>{
    const {get,stores}=window.testSurface;
    return get(stores.chatId)==='delete-history'&&document.querySelector('[data-chat-id="delete-history"]')&&get(stores.pinnedChats).length===1;
   });
  }));
  await tabs[0].evaluate(()=>{
   const {queueChatAction}=window.testSurface;
   queueChatAction('delete-history','delete',value=>value);
   window.lastActionToast.componentProps.onUndo();
  });
  assert.equal(await tabs[1].evaluate(()=>window.testSurface.get(window.testSurface.stores.chatId)),'delete-history');
  await tabs[0].evaluate(()=>{
   const {queueChatAction}=window.testSurface;
   queueChatAction('delete-history','delete',value=>value);
   window.lastActionToast.componentProps.onClose();
  });
  await Promise.all(tabs.map(tab=>tab.waitForFunction(()=>{
   const {get,stores}=window.testSurface;
   return get(stores.chatId)===''&&!document.querySelector('[data-chat-id="delete-history"]')&&
    !document.querySelector('iframe')?.src.includes('/delete-history/')&&window.routeChanges?.at(-1)==='/';
  })));
  assert.deepEqual(await tabs[0].evaluate(()=>window.deletedChats),['delete-history']);
  await tabs[0].evaluate(()=>{
   window.bulkDeleteFixture=()=>new Promise(resolve=>{window.finishBulkDelete=resolve;});
   void window.testSurface.deleteAllChatHistory(value=>value);
  });
  await Promise.all(tabs.map((tab,index)=>tab.evaluate(index=>{
   const id=`delete-survivor-${index}`;
   const {stores}=window.testSurface;
   stores.pinnedChats.update(list=>[...list,{id,title:'Survivor',pinned:true,created_at:2,updated_at:2}]);
   window.chatComponent.$set({chatIdProp:id});
  },index)));
  await Promise.all(tabs.map((tab,index)=>tab.waitForFunction(index=>{
   const {get,stores}=window.testSurface;
   return get(stores.chatId)===`delete-survivor-${index}`;
  },index)));
  await tabs[0].evaluate(()=>window.finishBulkDelete(['delete-pinned']));
  await Promise.all(tabs.map((tab,index)=>tab.waitForFunction(index=>{
   const {get,stores}=window.testSurface;
   const id=`delete-survivor-${index}`;
   const pinned=get(stores.pinnedChats);
   return get(stores.chatId)===id&&pinned.length===1&&pinned[0].id===id;
  },index)));
  await tabs[0].evaluate(()=>{
   window.bulkDeleteFixture=async()=>['delete-survivor-1'];
   return window.testSurface.deleteAllChatHistory(value=>value);
  });
  await tabs[1].waitForFunction(()=>window.testSurface.get(window.testSurface.stores.chatId)===''&&
   window.testSurface.get(window.testSurface.stores.pinnedChats).length===0);
  assert.equal(await tabs[0].evaluate(()=>window.testSurface.get(window.testSurface.stores.chatId)),'delete-survivor-0');
 } finally { await deletionContext.close(); }
 assert.deepEqual(errors,[]);
 console.log('PASS: Chromium tabs share committed deletions, preserve undo and newer conversations, and clear removed frames and sidebar rows');

 const inspection=await page.evaluate(async()=>{
  const {Inspection,tick,writable}=window.testSurface;
  const language=writable({t:x=>x,language:'en'});
  const binding=id=>({chatId:id,sessionId:`${id}-session`,root:`/${id}`,modelId:'test-model'});
  const source=id=>`/api/v1/wanglab/dsh/chats/${id}/readonly/`;
  const component=new Inspection({target:document.body,props:{source:source('first'),binding:binding('first')},context:new Map([['i18n',language]])});
  await tick();
  const original=document.querySelector('iframe');
  const oldWindow=original.contentWindow;
  component.$set({source:source('second'),binding:binding('second')}); await tick(); await tick();
  const current=document.querySelector('iframe');
  const coldReplaced=current!==original&&current.getAttribute('src').startsWith(source('second'));
  const post=(type,sessionId,target,extra={})=>window.dispatchEvent(new MessageEvent('message',{origin:window.origin,source:target,data:{type,sessionId,...extra}}));
  post('wangh:dsh:runtime-state','first-session',oldWindow,{ready:true});
  post('wangh:dsh:ready','first-session',oldWindow,{workspaceRoot:'/first'}); await tick();
  const staleIgnored=current.classList.contains('invisible');
  post('wangh:dsh:runtime-state','second-session',current.contentWindow,{ready:true});
  post('wangh:dsh:ready','second-session',current.contentWindow,{workspaceRoot:'/second'}); await tick();
  const ready=!current.classList.contains('invisible');
  const frameSource=current.getAttribute('src');
  language.set({t:x=>x,language:'zh-CN'}); await tick();
  const localeResident=current===document.querySelector('iframe')&&frameSource===current.getAttribute('src');
  const sent=[];
  await window.waitForFixtureFrame(current);
  current.contentWindow.postMessage=message=>sent.push(message);
  component.$set({source:source('third'),binding:binding('third')}); await tick(); await tick();
  const request=sent.find(message=>message.type==='wangh:dsh:chat-rebind');
  const historyResident=current===document.querySelector('iframe')&&frameSource===current.getAttribute('src');
  post('wangh:dsh:runtime-state','third-session',current.contentWindow,{ready:true}); await tick();
  const waitsForRebind=current.classList.contains('invisible');
  post('wangh:dsh:chat-rebound','third-session',current.contentWindow,{requestId:request?.requestId,workspaceRoot:'/third'}); await tick();
  const rebound=!current.classList.contains('invisible');
  sent.length=0;
  component.$set({source:source('fourth'),binding:binding('fourth')}); await tick(); await tick();
  const failure=sent.find(message=>message.type==='wangh:dsh:chat-rebind');
  post('wangh:dsh:chat-rebound','fourth-session',current.contentWindow,{requestId:failure?.requestId,error:'Unavailable'}); await tick();
  const failed=Boolean(document.querySelector('[role="alert"]'));
  component.$set({source:source('fifth'),binding:binding('fifth')}); await tick(); await tick();
  const recoveredFrame=document.querySelector('iframe');
  const failureReplaced=current!==recoveredFrame&&recoveredFrame.getAttribute('src').startsWith(source('fifth'))&&!document.querySelector('[role="alert"]');
  component.$destroy();
  return {coldReplaced,staleIgnored,ready,localeResident,historyResident,waitsForRebind,rebound,failed,failureReplaced};
 });
 for (const [scenario,passed] of Object.entries(inspection)) assert.equal(passed,true,`inspection: ${scenario}`);
 assert.deepEqual(errors,[]);
 console.log('PASS: search inspection cold/failure replacement, stale messages, locale reuse, ready + rebind handshake');

 await page.evaluate(async()=>{
  const {Surface,tick,writable}=window.testSurface;
  window.coldDraftBinding={chatId:'draft-restart',sessionId:'native-injected',root:'/owned-workspace',projectId:null,folderId:null,locked:false,chatPath:'/',folders:[]};
  window.coldDraftRequests=[];window.coldDraftContextReady=false;window.coldDraftOriginalFetch=window.fetch;
  window.fetch=async(url,options)=>{
   if(!String(url).includes('/_wangh/workspace'))return window.coldDraftOriginalFetch(url,options);
   window.coldDraftRequests.push(String(url));window.coldDraftContextReady=true;
   return {ok:true,status:200,json:async()=>window.coldDraftBinding};
  };
  window.coldDraftComponent=new Surface({target:document.body,props:{chatId:'draft-restart',modelId:'test-model',locale:'en'},context:new Map([['i18n',writable({t:x=>x,language:'en'})]])});
  await tick();window.coldDraftFrame=document.querySelector('iframe');
 });
 await waitForFrame('coldDraftFrame');
 const coldDraft=await page.evaluate(async()=>{
  const {tick}=window.testSurface;
  const component=window.coldDraftComponent,frame=window.coldDraftFrame;
  const binding=window.coldDraftBinding,requests=window.coldDraftRequests;
  frame.contentWindow.__WANGH_WORKSPACE__=binding;
  frame.contentDocument.body.innerHTML='<textarea id="restart-draft">Unsent draft survives</textarea>';
  const files=frame.contentWindow.unsentFiles=[new File(['keep'],'unsent.txt')];
  const source=frame.getAttribute('src'),sent=[];
  const post=(type,extra={})=>window.dispatchEvent(new MessageEvent('message',{origin:window.origin,source:frame.contentWindow,data:{type,sessionId:binding.sessionId,...extra}}));
  const settle=async()=>{for(let i=0;i<15;i++){await Promise.resolve();await tick();}};
  frame.contentWindow.postMessage=message=>{
   if(message.type!=='wangh:dsh:chat-rebind')return;
   sent.push(message);
   queueMicrotask(()=>post('wangh:dsh:chat-rebound',{requestId:message.requestId,workspaceRoot:binding.root,...(window.coldDraftContextReady?{}:{error:'Synthetic missing ephemeral context'})}));
  };
  const normalWorkspaceGets=requests.length;
  post('wangh:dsh:runtime-state',{ready:false,error:'Synthetic first initialization failure',agentPreset:'preset-default'});
  await settle();
  window.dispatchEvent(new Event('wangh:connection-restored'));
  await settle();
  const recoveryUrl=requests[0]===undefined?null:new URL(requests[0],window.origin);
  const result={normalWorkspaceGets,recoveryWorkspaceGets:requests.length,rebinds:sent.length,
   sessionUnchanged:sent[0]?.sessionId===binding.sessionId,rootUnchanged:sent[0]?.workspaceRoot===binding.root,
   recoverySession:recoveryUrl?.searchParams.get('recoverSessionId')??null,recoveryRoot:recoveryUrl?.searchParams.get('recoverWorkspaceRoot')??null,
   recoveryPreset:recoveryUrl?.searchParams.get('recoverAgentPreset')??null,
   ready:document.querySelector('[data-dsh-surface]').getAttribute('aria-busy')==='false'&&!document.querySelector('.surface-error'),
   failed:!!document.querySelector('.surface-error'),resident:frame===document.querySelector('iframe')&&source===frame.getAttribute('src'),
   unsentText:frame.contentDocument.querySelector('#restart-draft').value==='Unsent draft survives',unsentFiles:frame.contentWindow.unsentFiles===files};
  window.fetch=window.coldDraftOriginalFetch;component.$destroy();
  for(const key of ['coldDraftBinding','coldDraftRequests','coldDraftContextReady','coldDraftOriginalFetch','coldDraftComponent','coldDraftFrame'])delete window[key];
  return result;
 });
 console.log('COLD_DRAFT_RECEIPT '+JSON.stringify(coldDraft));
 assert.deepEqual(coldDraft,{normalWorkspaceGets:0,recoveryWorkspaceGets:1,rebinds:1,sessionUnchanged:true,rootUnchanged:true,
  recoverySession:'native-injected',recoveryRoot:'/owned-workspace',recoveryPreset:'preset-default',ready:true,failed:false,resident:true,unsentText:true,unsentFiles:true});
 assert.deepEqual(errors,[]);
 console.log('PASS: initial draft failure reconstructs HTTP context once before the resident rebind and preserves its original session, root, input, and files');
} finally {await browser.close()}
