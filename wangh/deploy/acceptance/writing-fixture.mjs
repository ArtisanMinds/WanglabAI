import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { build } from 'esbuild';
import postcss from 'postcss';
import tailwind from '@tailwindcss/postcss';
import { compile, preprocess } from 'svelte/compiler';
import { vitePreprocess } from '@sveltejs/vite-plugin-svelte';

const repo = fileURLToPath(new URL('../../../', import.meta.url));
const mocks = {
  '$app/stores': `import { writable } from 'svelte/store';
    const read=()=>({url:new URL(location.href),state:history.state??{}});
    export const page=writable(read()),sync=()=>page.set(read()); window.addEventListener('popstate',sync);`,
  '$app/navigation': `import {sync} from '$app/stores';
    export const beforeNavigate=()=>{},goto=async path=>window.writingNavigate(path);
    export const pushState=(url,state)=>{history.pushState(state,'',url);sync();};
    export const replaceState=(url,state)=>{history.replaceState(state,'',url);sync();};`,
  '$app/environment': 'export const browser=true,dev=false;',
  '$lib/stores': `import {writable} from 'svelte/store'; export const user=writable({id:'owner'}),settings=writable({}),folders=writable([]),mobile=writable(false);`,
  '$lib/apis/library': `export const libraryResponse=async(_token,url,init={})=>{const r=await fetch('https://writing.invalid/api'+url,init);if(!r.ok)throw new Error((await r.json()).detail);return r;};
export const request=async(...args)=>(await libraryResponse(...args)).json();
export const getLibraryStorage=(token,group,signal)=>request(token,'/storage'+(group?'?'+new URLSearchParams({group_id:group}):''),{signal});`,
  '$lib/apis/users': 'export const searchUsers=()=>fetch("/api/users/search"),getUserInfoById=()=>fetch("/api/users/lookup");',
  '$lib/apis/groups': 'export const getPermissionGroups=()=>fetch("/api/groups");',
  '$lib/apis/projects': 'export const createWorkspaceDirectory=()=>{},uploadWorkspaceFile=()=>{},getWorkspaceFiles=()=>{},renameWorkspaceEntry=()=>{};',
  '$lib/utils': 'export const formatFileSize=String,copyToClipboard=async()=>true;',
  'svelte-sonner': 'export const toast={error(){},success(){},info(){},warning(){}};',
};
mocks['lucide-svelte'] = [
  'ArrowLeft', 'BookOpen', 'ChevronDown', 'ChevronRight', 'ChevronUp', 'Copy', 'Download', 'FileCode2', 'FileDown', 'FilePlus', 'FileText', 'Files', 'Folder', 'FolderOpen',
  'FolderTree', 'History', 'Image', 'ImagePlus', 'NotebookPen', 'Pencil', 'Play', 'Plus', 'RotateCw', 'Save', 'Sparkles', 'SpellCheck',
  'Search', 'Trash2', 'TriangleAlert', 'UserRoundPlus', 'X'
].map(icon => `export {default as ${icon}} from 'lucide-svelte/icons/${icon.replace(/([a-z])([A-Z0-9])/g, '$1-$2').toLowerCase()}';`).join('\n');
const realComponents = new Set(['LibraryWriting.svelte', 'LibraryWritingFileTree.svelte', 'LibraryWritingFileIcon.svelte', 'CodeEditor.svelte',
  'LibraryGuideModelFields.svelte', 'LibraryWritingAnnotations.svelte', 'UploadDropHint.svelte', 'SegmentedControl.svelte', 'PanelResizeHandle.svelte',
  'AttachmentUploadMenu.svelte', 'WorkspaceFileMenu.svelte', 'WorkspaceFileDialog.svelte', 'MemberSelector.svelte',
  'Pagination.svelte', 'Checkbox.svelte', 'LibraryWorkspaceHeading.svelte', 'LibraryWritingPresence.svelte',
  'LibraryWorkspaceSidebar.svelte', 'LibraryWritingSidebar.svelte', 'LibraryWritingTrash.svelte', 'LibraryWritingProjectList.svelte', 'LibraryWritingCollaborators.svelte',
  'Selector.svelte', 'ModelItem.svelte', 'ModelItemMenu.svelte', 'Tooltip.svelte', 'LibraryWorkspaceTabs.svelte', 'StatusDot.svelte',
  'LibraryStorageFooter.svelte', 'StorageUsageFooter.svelte', 'LibraryWritingDictionary.svelte', 'LibraryWritingHistory.svelte',
  'LibraryWritingProofreading.svelte']);
const bundle = await build({
  absWorkingDir: repo, bundle: true, write: false, outdir: 'writing-test-bundle', format: 'iife', platform: 'browser', conditions: ['svelte'],
  loader: {'.woff':'dataurl','.woff2':'dataurl','.ttf':'dataurl'},
  define: {APP_VERSION:'"test"',APP_BUILD_HASH:'"test"'},
  stdin: { resolveDir: repo, contents: `import Screen from './src/lib/components/library/LibraryWriting.svelte';
    import Tabs from './src/lib/components/library/LibraryWorkspaceTabs.svelte';
    import {librarySidebarContext,librarySidebarDefaultWidth} from './src/lib/components/library/LibraryWorkspaceSidebar.svelte';
    import {createWritingInvitations,writingInvitationsContext} from './src/lib/stores/writingInvitations';
    import {writable} from 'svelte/store';
    window.writingCompact=writable(false);
    const invitations=createWritingInvitations(reason=>{throw reason;});
    const socketHandlers=new Map();
    invitations.watchSocket({on:(name,handler)=>socketHandlers.set(name,handler)});
    window.writingInvitationEvent=(data={})=>socketHandlers.get('writing-invitations')(data);
    const context=new Map([
      ['i18n',writable({language:'en',t:(key, vars)=>(vars?.defaultValue??key).replace(/{{(\\w+)}}/g, (_, name)=>vars?.[name]??name)})],
      ['libraryResearchGroups',writable([{id:'lab',name:'Research Lab'},{id:'other',name:'Other Lab'}])],
      [librarySidebarContext,{compact:window.writingCompact,desktopOpen:writable(true),compactOpen:writable(false),
        width:writable(librarySidebarDefaultWidth),maxWidth:writable(480)}],
      [writingInvitationsContext,invitations]
    ]);
    let current;
    window.writingNavigate=path=>{
      if (path !== '/library' && path !== '/library/tex') return;
      current?.$destroy();
      const Component=path === '/library' ? Tabs : Screen;
      current=new Component({target:document.body,context});
    };
    window.mountWriting=()=>{
      invitations.setAccount('owner');
      window.writingNavigate('/library/tex');
    };` },
  plugins: [{ name: 'writing-harness', setup(esbuild) {
    esbuild.onResolve({ filter: /Modal\.svelte\?real$/ }, () => ({path: path.join(repo, 'src/lib/components/common/Modal.svelte'), suffix:'?real'}));
    esbuild.onResolve({ filter: /.*/ }, ({path: name}) => name in mocks ? {path: name, namespace: 'mock'} : undefined);
    esbuild.onLoad({ filter: /.*/, namespace: 'mock' }, ({path: name}) => ({contents: mocks[name], resolveDir: repo}));
    esbuild.onLoad({ filter: /\.svelte$/ }, async ({path: filename, suffix}) => {
      const basename = path.basename(filename);
      let source = (suffix === '?real' || realComponents.has(basename) || /\/(node_modules|icons)\//.test(filename)) ? fs.readFileSync(filename, 'utf8') : '';
      if (basename === 'LibraryWritingDictionary.svelte') source = source.replace('Modal.svelte', 'Modal.svelte?real');
      if (basename === 'Modal.svelte' && suffix !== '?real') source = '<script>export let show;</script>{#if show}<div role="dialog" aria-label="Project action"><slot /></div>{/if}';
      if (basename === 'ConfirmDialog.svelte')
        source = '<script>export let show;export let title;export let message;export let confirmLabel;export let onConfirm;</script>{#if show}<div role="dialog" aria-label={title}>{message}<button onclick={() => {show=false;onConfirm();}}>{confirmLabel}</button></div>{/if}';
      if (basename === 'ProfilePreview.svelte') source = '<slot />';
      if (basename === 'PDFViewer.svelte') source = `<script>
        export let url; export let documentId; export let highlights=[];
        export const currentPdfPoint=()=>({page:1,x:12,y:34});
        export const pagePointRect=(page,x,y,width,height)=>({page,x,y,width,height});
        export const revealRegion=async rect=>{window.lastPdfRegion=rect;};
        </script><div data-test-pdf-url={url} data-test-pdf-key={documentId} data-test-highlight={highlights.length}>PDF viewer</div>`;
      const processed = await preprocess(source, vitePreprocess(), {filename});
      return {contents: compile(processed.code, {filename, generate: 'client', css: 'injected', compatibility: {componentApi: 4}}).js.code,
        resolveDir: path.dirname(filename)};
    });
  }}]
});

const stylesPath = path.join(repo, 'src/tailwind.css');
const styles = await postcss([tailwind()]).process(fs.readFileSync(stylesPath, 'utf8'), {from:stylesPath});
export async function mountWritingFixture(page) {
  await page.addStyleTag({content:styles.css});
  for (const asset of bundle.outputFiles) {
    if (asset.path.endsWith('.css')) await page.addStyleTag({content:asset.text});
    if (asset.path.endsWith('.js')) await page.addScriptTag({content:asset.text});
  }
  await page.evaluate(() => { localStorage.token='fixture'; window.mountWriting(); });
}

export async function pasteWritingText(page, text) {
  await page.context().grantPermissions(['clipboard-read', 'clipboard-write'], {origin:'https://writing.invalid'});
  await page.evaluate(value => navigator.clipboard.writeText(value), text);
  await page.keyboard.press('Control+v');
}
