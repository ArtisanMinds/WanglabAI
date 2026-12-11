import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { build } from 'esbuild';
import postcss from 'postcss';
import tailwind from '@tailwindcss/postcss';
import { compile, preprocess } from 'svelte/compiler';
import { vitePreprocess } from '@sveltejs/vite-plugin-svelte';
import { launchChromium } from './chromium.mjs';

const repo = fileURLToPath(new URL('../../../', import.meta.url));
const dependencies = fs.realpathSync(path.join(repo, 'node_modules')) + path.sep;
const app = path.join(repo, 'src/routes/(app)');
const actual = new Set([
  path.join(app, '+layout.svelte'),
  path.join(app, 'library/+layout.svelte'),
  path.join(repo, 'src/lib/components/layout/Sidebar.svelte'),
  path.join(repo, 'src/lib/components/layout/Sidebar/ChatItem.svelte'),
  path.join(repo, 'src/lib/components/layout/Sidebar/UserMenu.svelte'),
  path.join(repo, 'src/lib/components/library/LibraryWorkspaceSidebar.svelte'),
  path.join(repo, 'src/lib/components/common/Collapsible.svelte'),
  path.join(repo, 'src/lib/components/common/Folder.svelte'),
  path.join(repo, 'src/lib/components/common/PanelResizeHandle.svelte')
]);
const mocks = {
  '$app/environment': 'export const browser = true;',
  '$app/navigation': `import {page, navigation} from '$app/stores';
    export const afterNavigate = callback => navigation.push(callback);
    export const goto = async target => {
      const from = {url: new URL(location.href)};
      const url = new URL(target, location.href);
      history.pushState(null, '', url);
      page.set({url, route: {id: '/(app)' + url.pathname}, params: {}});
      for (const callback of navigation) callback({from});
    };`,
  '$app/stores': `import {writable} from 'svelte/store';
    export const page = writable({url: new URL(location.href), route: {id: '/(app)' + location.pathname}, params: {}});
    export const navigation = [];`,
  '$lib/stores': `import {writable as store} from 'svelte/store';
    export const mobile = store(innerWidth < 768);
    addEventListener('resize', () => mobile.set(innerWidth < 768));
    export const config=store({version:'test',features:{enable_library:true}}),user=store({id:'test',role:'user',name:'Sidebar account with a long name for testing overflow'}),
      settings=store({version:'test'}),chats=store([]),chatId=store(''),chatUpdatedAtUpdates=store({}),tags=store([]),
      folders=store([]),showSidebar=store(false),showSettings=store(false),showShortcuts=store(false),showChangelog=store(false),
      showSearch=store(false),showSkillMarket=store(false),showControls=store(false),showArchivedChats=store(false),pinnedChats=store([]),
      scrollPaginationEnabled=store(false),currentChatPage=store(1),isApp=store(false),selectedFolder=store(null),WEBUI_NAME=store('WanglabAI'),
      activeChatIds=store(new Set()),chatAttention=store({}),chatTitleUpdates=store({}),
      sidebarWidth=store(260),socket=store(null),models=store([]),modelCatalogStatus=store('ready'),banners=store([]);
    export const registerFolderRefreshHandler=()=>()=>{},refreshFolderChatLists=async()=>{};`,
  '$lib/constants': `export const WEBUI_API_BASE_URL='/api/v1',WEBUI_BASE_URL='';`,
  '$lib/apis': 'export const getModels=async()=>[],getUsage=async()=>null;',
  '$lib/apis/auths': 'export const userSignOut=async()=>null;',
  '$lib/apis/configs': 'export const getBanners=async()=>[],markBannersLoaded=()=>{},resetBannersLoaded=()=>{};',
  '$lib/apis/subscriptions': 'export const claimMyLowBalanceNotice=async()=>false;',
  '$lib/apis/users': 'export const getUserSettings=async()=>({ui:{version:"test"}}),sanitizeUserSettings=settings=>settings;',
  '$lib/apis/chats': `const now = Math.floor(Date.now() / 1000);
    const rows = Array.from({length: 60}, (_, index) => ({id: 'chat-' + index,
      title: 'Conversation ' + (index + 1) + ' — 3D scanning and reconstruction project progress',
      created_at: now - index, updated_at: now - index, time_range: 'Today'}));
    export const CHAT_FOLDER_MOVED_EVENT='wangh:chat-folder-moved',getChatList=async()=>rows,getAllTags=async()=>[],
    getPinnedChatList=async()=>[],toggleChatPinnedStatusById=async()=>null,getChatById=async()=>null,getChatLocation=async()=>null,
    cloneChatById=async()=>null,updateChatById=async()=>null,updateChatFolderIdById=async()=>null,importChats=async()=>[];`,
  '$lib/apis/folders': 'export const createNewFolder=async()=>null,getFolders=async()=>[];',
  '$lib/apis/library': 'export const listResearchGroups=async()=>({items:[]});',
  '$lib/apis/library/writing': 'export const writingErrorMessage=String,projectInvitations=async()=>({items:[]}),respondToInvitation=async()=>({});',
  '$lib/utils/chatActions': `import {writable} from 'svelte/store';
    export const confirmedChatDeletions=writable(new Set()),pendingChatActions=writable(new Set()),
      queueChatAction=()=>{},listenForChatDeletions=()=>()=>{};
    export const chatListRequest=()=>({
      token:localStorage.token, isCurrent:()=>true, areTagsCurrent:()=>true, filter:list=>list
    });`,
  '$lib/utils/chatState': 'export const reconcileChatStates=()=>{},withChatRecency=chats=>chats,withLocatedChat=chats=>chats,isLocatedPastLoaded=()=>false,applyChatTitle=()=>{},chatIndicator=()=>null,displayChatTitle=title=>title;',
  '$lib/utils/load-skill-market': 'export const loadSkillMarket=async()=>null,preloadSkillMarket=()=>{};',
  '$lib/dayjs': "export {default} from 'dayjs';",
  'svelte-sonner': 'export const toast={error(){},warning(){}};',
};
const fixture = 'sidebar-fixture.svelte';
const bundle = await build({absWorkingDir:repo,bundle:true,write:false,platform:'browser',format:'iife',conditions:['svelte'],
  stdin:{resolveDir:repo,contents:`import Fixture from './${fixture}';new Fixture({target:document.body});`},
  plugins:[{name:'sidebar-fixture',setup(esbuild) {
    esbuild.onResolve({filter:/.*/},({path:name}) => name in mocks ? {path:name,namespace:'mock'} : undefined);
    esbuild.onLoad({filter:/.*/,namespace:'mock'},({path:name}) => ({contents:mocks[name],resolveDir:repo}));
    esbuild.onResolve({filter:/^\$lib\/utils\/dshStorage$/},() => ({path:path.join(repo,'src/lib/utils/dshStorage.ts')}));
    esbuild.onResolve({filter:/\.svelte$/},args => ({path:args.path.startsWith('$lib/')
      ? path.join(repo,'src/lib',args.path.slice(5)) : path.resolve(args.resolveDir,args.path)}));
    esbuild.onLoad({filter:/\.svelte$/},async ({path:filename}) => {
      const name = path.basename(filename);
      let source = actual.has(filename) || filename.startsWith(dependencies)
        ? fs.readFileSync(filename,'utf8') : '';
      if (name === fixture) source = `<script>
        import {setContext} from 'svelte'; import {writable} from 'svelte/store';
        import App from './src/routes/(app)/+layout.svelte';
        import Library from './src/routes/(app)/library/+layout.svelte';
        import Sidebar from '$lib/components/library/LibraryWorkspaceSidebar.svelte';
        import {page} from '$app/stores'; import {goto} from '$app/navigation';
        setContext('i18n',writable({t:text=>text, on(){}, off(){}, isInitialized:true}));
        </script><App>{#if $page.url.pathname.startsWith('/library')}<Library>
          {#if $page.url.pathname.startsWith('/library/tex')}
            <Sidebar id="library-writing-sidebar"><nav aria-label="Writing">Writing contents</nav></Sidebar>
          {/if}
          <button onclick={() => goto('/library')}>Catalog fixture</button>
          <button onclick={() => goto('/library/tex')}>Writing fixture</button>
          <button onclick={() => goto('/library/tex/templates')}>Templates fixture</button>
          <button onclick={() => goto('/')}>Chat fixture</button>
        </Library>{:else}<button onclick={() => goto('/library')}>Return to Library fixture</button>{/if}</App>`;
      if (name === 'LibraryCatalog.svelte') source = `<script>
        import Sidebar from './LibraryWorkspaceSidebar.svelte'; export let active;
        </script><Sidebar id="library-catalog-sidebar" {active}><nav aria-label="Catalog">Catalog contents</nav></Sidebar>`;
      if (name === 'Tooltip.svelte') source = '<slot />';
      const prepared = await preprocess(source,vitePreprocess(),{filename});
      return {contents:compile(prepared.code,{filename,generate:'client',css:'injected',compatibility:{componentApi:4}}).js.code,
        resolveDir:path.dirname(filename)};
    });
  }}]
});
const styles = await Promise.all(['tailwind.css','app.css'].map(async name => {
  const filename = path.join(repo,'src',name);
  return (await postcss([tailwind()]).process(fs.readFileSync(filename,'utf8'),{from:filename})).css;
}));
const pdfStyles = fs.readFileSync(path.join(repo,'node_modules/pdfjs-dist/legacy/web/pdf_viewer.css'),'utf8');
const browser = await launchChromium();
try {
  const errors = [];
  const setup = async viewport => {
    const page = await browser.newPage({viewport});
    page.on('pageerror',error => errors.push(error.message));
    await page.route('https://sidebar.invalid/**',route => route.fulfill({contentType:'text/html',body:'<!doctype html><body></body>'}));
    await page.goto('https://sidebar.invalid/library');
    return page;
  };
  const mount = async page => {
    await page.addStyleTag({content:styles.join('\n')});
    await page.addScriptTag({content:bundle.outputFiles[0].text});
  };
  const globalOpen = page => page.locator('#sidebar[data-state="true"]');
  const libraryClose = page => page.locator('header button[aria-controls^="library-"][aria-expanded="true"]');
  const libraryOpen = page => page.locator('header button[aria-controls^="library-"][aria-expanded="false"]');
  const stored = page => page.evaluate(() => [localStorage.getItem('sidebar'),localStorage.getItem('librarySidebarOpen')]);
  const account = page => globalOpen(page).getByRole('button').filter({has:page.getByRole('img',{name:'Open User Profile Menu'})});
  const dragGlobalSidebar = async (page, targetX) => {
    const handle = await page.locator('#sidebar-resizer').boundingBox();
    const startX = handle.x + handle.width / 2;
    const startY = handle.y + handle.height / 2;
    await page.mouse.move(startX,startY);
    await page.mouse.down();
    assert.equal(await page.locator('html[data-sidebar-resizing]').count(),1,'Pointer reached the global sidebar resize handle');
    await page.mouse.move(targetX,startY);
    await page.mouse.up();
    return page.evaluate(() => Number(localStorage.getItem('sidebarWidth')));
  };
  const checkAccount = async (page, sidebarWidth) => {
    await page.waitForFunction(width => document.querySelector('#sidebar[data-state="true"]')?.offsetWidth === width,sidebarWidth);
    const dimensions = await account(page).evaluate(trigger => {
      const sidebar = trigger.closest('#sidebar');
      const footer = sidebar.querySelector('.sidebar-bg-gradient-to-t').parentElement;
      const style = getComputedStyle(footer);
      const avatar = trigger.querySelector('img');
      const name = avatar.parentElement.nextElementSibling;
      return {sidebarWidth:sidebar.offsetWidth,footerWidth:footer.offsetWidth,triggerWidth:trigger.offsetWidth,position:style.position,
        shadow:style.boxShadow,avatarWidth:avatar.offsetWidth,nameTruncated:name.scrollWidth > name.clientWidth && getComputedStyle(name).textOverflow === 'ellipsis'};
    });
    assert.equal(dimensions.footerWidth,dimensions.sidebarWidth,'Account footer width after loading PDF viewer styles');
    assert.equal(dimensions.triggerWidth,dimensions.sidebarWidth - 12);
    assert.equal(dimensions.position,'sticky');
    assert.equal(dimensions.shadow,'none');
    assert.equal(dimensions.avatarWidth,28);
    if (sidebarWidth === 220) assert.equal(dimensions.nameTruncated,true);
  };
  const desktop = {width:1440,height:900};
  const phone = {width:390,height:844};
  const page = await setup(desktop);
  const catalog = page.locator('#library-catalog-sidebar');
  const writing = page.locator('#library-writing-sidebar');
  await mount(page);
  await globalOpen(page).waitFor();
  await catalog.waitFor();
  await libraryClose(page).waitFor();
  const expanded = await page.locator('header').boundingBox();
  const global = await globalOpen(page).boundingBox();
  assert.ok(global.x + global.width <= expanded.x + 1);
  await catalog.getByRole('button',{name:'Resize sidebar'}).press('ArrowRight');
  const width = (await catalog.boundingBox()).width;
  assert.equal(width,248);
  await page.getByRole('button',{name:'Writing fixture'}).click();
  await writing.waitFor();
  assert.equal((await writing.boundingBox()).width,width);
  await page.addStyleTag({content:pdfStyles});
  const wideSidebar = await dragGlobalSidebar(page,500);
  assert.ok(wideSidebar > 450,'The global sidebar expanded past its default width');
  await checkAccount(page,wideSidebar);
  await account(page).click();
  await page.getByRole('menuitem',{name:'Settings',exact:true}).waitFor();
  await page.keyboard.press('Escape');
  await page.getByRole('menu').waitFor({state:'hidden'});
  const narrowSidebar = await dragGlobalSidebar(page,20);
  assert.equal(narrowSidebar,220);
  await checkAccount(page,narrowSidebar);
  const history = globalOpen(page).locator('[data-sidebar-history]');
  const backToLatest = globalOpen(page).getByRole('button',{name:'Back to latest',exact:true});
  await history.getByRole('link',{name:/^Conversation 1 /}).waitFor();
  await backToLatest.waitFor({state:'hidden'});
  const showBackToLatest = () => history.evaluate(element => element.scrollTo(0, element.clientHeight + 100));
  const checkReturnedToLatest = async () => {
    await page.waitForFunction(() => document.querySelector('[data-sidebar-history]').scrollTop === 0);
    await backToLatest.waitFor({state:'hidden'});
  };
  const fullHistoryHeight = (await history.boundingBox()).height;
  await showBackToLatest();
  await backToLatest.waitFor();
  const button = await backToLatest.boundingBox();
  const historyBox = await history.boundingBox();
  const accountBox = await account(page).boundingBox();
  assert.ok(button.y >= historyBox.y + historyBox.height, 'The arrow stays outside the scrollport that clips conversation titles');
  assert.equal(historyBox.height, fullHistoryHeight, 'Showing the arrow preserves the history viewport');
  assert.ok(Math.abs(button.y + button.height / 2 - accountBox.y - accountBox.height / 2) <= 1, 'The arrow aligns with the account row');
  assert.ok(button.x >= accountBox.x + accountBox.width, 'The account menu and arrow have separate hit targets');
  assert.ok(button.x >= historyBox.x + historyBox.width / 2 && button.x + button.width <= historyBox.x + historyBox.width);
  assert.equal((await backToLatest.innerText()).trim(), '');
  assert.equal(await backToLatest.locator('svg').count(), 1);
  const lightBackground = await backToLatest.evaluate(element => getComputedStyle(element).backgroundColor);
  const screenshotDir = process.env.SIDEBAR_SCREENSHOT_DIR;
  if (screenshotDir) await globalOpen(page).screenshot({path:path.join(screenshotDir, 'sidebar-back-to-latest-light.png')});
  await backToLatest.click();
  await checkReturnedToLatest();
  assert.equal((await history.boundingBox()).height, fullHistoryHeight);
  await page.evaluate(() => document.documentElement.classList.add('dark'));
  await showBackToLatest();
  await backToLatest.waitFor();
  assert.notEqual(await backToLatest.evaluate(element => getComputedStyle(element).backgroundColor), lightBackground);
  if (screenshotDir) await globalOpen(page).screenshot({path:path.join(screenshotDir, 'sidebar-back-to-latest-dark.png')});
  await backToLatest.press('Enter');
  await checkReturnedToLatest();
  await page.evaluate(() => document.documentElement.classList.remove('dark'));
  await page.getByRole('button',{name:'Templates fixture'}).click();
  await writing.waitFor();
  await libraryClose(page).click();
  await writing.waitFor({state:'hidden'});
  await globalOpen(page).getByRole('button',{name:'Close Sidebar',exact:true}).click();
  await globalOpen(page).waitFor({state:'hidden'});
  assert.deepEqual(await stored(page),['false','false']);
  await page.reload();
  await mount(page);
  await libraryOpen(page).waitFor();
  await writing.waitFor({state:'hidden'});
  assert.equal(await globalOpen(page).count(),0);
  await page.getByRole('button',{name:'Catalog fixture'}).click();
  await catalog.waitFor({state:'attached'});
  assert.equal(await catalog.isVisible(),false);
  await page.getByRole('button',{name:'Chat fixture'}).click();
  await globalOpen(page).waitFor();
  await globalOpen(page).getByRole('button',{name:'Close Sidebar',exact:true}).click();
  await globalOpen(page).waitFor({state:'hidden'});
  await page.reload();
  await mount(page);
  await page.locator('#sidebar').getByRole('button',{name:'Open Sidebar',exact:true}).waitFor();
  await page.getByRole('button',{name:'Return to Library fixture'}).click();
  await libraryOpen(page).waitFor();
  assert.deepEqual(await stored(page),['false','false']);
  await page.setViewportSize(phone);
  await libraryOpen(page).click();
  await page.getByRole('dialog',{name:'Library sidebar',exact:true}).waitFor();
  assert.deepEqual(await stored(page),['false','false']);
  await page.setViewportSize(desktop);
  await libraryOpen(page).waitFor();
  await page.setViewportSize(phone);
  await libraryOpen(page).waitFor();
  assert.equal(await page.getByRole('dialog',{name:'Library sidebar',exact:true}).count(),0);
  await page.locator('header').getByRole('button',{name:'Open Sidebar',exact:true}).click();
  await globalOpen(page).waitFor();
  assert.deepEqual(await stored(page),['false','false']);
  await page.setViewportSize(desktop);
  await globalOpen(page).waitFor({state:'hidden'});
  await page.locator('#sidebar').getByRole('button',{name:'Open Sidebar',exact:true}).click();
  await globalOpen(page).waitFor();
  await libraryOpen(page).click();
  await catalog.waitFor();
  assert.equal((await catalog.boundingBox()).width,width);
  assert.deepEqual(await stored(page),['true','true']);
  await page.getByRole('button',{name:'Chat fixture'}).click();
  await globalOpen(page).waitFor({state:'hidden'});
  await page.getByRole('button',{name:'Return to Library fixture'}).click();
  await globalOpen(page).waitFor();
  await catalog.waitFor();
  await page.setViewportSize(phone);
  await catalog.waitFor({state:'hidden'});
  await globalOpen(page).waitFor({state:'hidden'});
  await page.setViewportSize(desktop);
  await catalog.waitFor();
  await globalOpen(page).waitFor();
  const firstPhone = await setup(phone);
  await mount(firstPhone);
  await libraryOpen(firstPhone).waitFor();
  assert.equal(await globalOpen(firstPhone).count(),0);
  assert.deepEqual(await stored(firstPhone),[null,null]);
  await firstPhone.setViewportSize(desktop);
  await firstPhone.locator('#library-catalog-sidebar').waitFor();
  await globalOpen(firstPhone).waitFor();
  assert.deepEqual(errors,[]);
  console.log('PASS: sidebar preferences, mobile drawers, account footer sizing, and Back to latest');
} finally {
  await browser.close();
}
