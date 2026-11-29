<script lang="ts">
	import { getContext, type Snippet } from 'svelte';
	import type { Writable } from 'svelte/store';
	import type { i18n as I18n } from 'i18next';
	import LibraryIcon from '$lib/components/icons/ArchiveBox.svelte';
	import LibraryStorageFooter from './LibraryStorageFooter.svelte';
	import Folder from '$lib/components/icons/Folder.svelte';
	import FolderPlus from '$lib/components/icons/NewFolderAlt.svelte';
	import Star from '$lib/components/icons/Star.svelte';
	import ChevronRight from '$lib/components/icons/ChevronRight.svelte';
	import Spinner from '$lib/components/common/Spinner.svelte';
	import ProfileImage from '$lib/components/chat/Messages/ProfileImage.svelte';
	import { user } from '$lib/stores';
	import { FileText, ChartNoAxesColumn, Users, Languages, Inbox, NotebookPen } from 'lucide-svelte';
	import { folderTree } from '$lib/utils/folderTree';
	import type { LibraryFolder, LibraryGroup } from '$lib/apis/library';
	import WorkspaceFileMenu from '$lib/components/projects/WorkspaceFileMenu.svelte';
	import Tooltip from '$lib/components/common/Tooltip.svelte';
	import LibraryWorkspaceTabs from './LibraryWorkspaceTabs.svelte';
	import LibrarySidebarTags from './LibrarySidebarTags.svelte';
	import LibraryWorkspaceSidebar, { librarySidebarContext, type LibrarySidebarState } from './LibraryWorkspaceSidebar.svelte';
	type GroupTab = 'papers' | 'overview' | 'members' | 'terms' | 'requests';
	type Facet = { name: string; count: number };
	export let folders: LibraryFolder[] = [];
	export let foldersLoaded = true;
	export let storageRevision = 0;
	export let selected: string | null = null;
	export let busy = false;
	export let dropTarget: string | null = null;
	export let dragging = false;
	export let favoriteOnly = false;
	export let tags: Facet[] = [];
	export let selectedTags: string[] = [];
	export let activeTasks = 0;
	export let active = true;
	export let notes = false;
	export let onSelect: (id: string | null) => void;
	export let onCreate: () => void;
	export let onAction: (folder: LibraryFolder, action: string) => void;
	export let onDragStart: (event: DragEvent, folder: LibraryFolder) => void;
	export let onDragEnd: () => void;
	export let onDrop: (folder: LibraryFolder) => void;
	export let onFavorite: () => void;
	export let onTags: (next: string[]) => void = () => {};
	export let onTasks: () => void = () => {};
	export let researchGroups: LibraryGroup[] = [];
	export let selectedGroup: string | null = null;
	export let groupTab: GroupTab = 'papers';
	export let groupTags: Facet[] = [];
	export let groupSelectedTags: string[] = [];
	export let groupPeople: { user_id: string; name: string }[] = [];
	export let groupSharers: string[] = [];
	export let onGroupTab: (tab: GroupTab) => void = () => {};
	export let onGroupFilter: (next: { tags?: string[]; sharers?: string[] }) => void = () => {};
	const i18n = getContext<Writable<I18n>>('i18n');
	const { compact, compactOpen } = getContext<LibrarySidebarState>(librarySidebarContext);
	const folderActions = [{ id: 'create', label: 'New sub-bookshelf', icon: FolderPlus }];
	let expanded = new Set<string>();
	let collapsed = new Set<string>();
	let initializedRoot: string | null = null;
	let revealedSelection: string | null | undefined;
	$: groupMode = Boolean(selectedGroup);
	$: currentGroup = researchGroups.find((group) => group.id === selectedGroup);
	$: groupSections = currentGroup ? [
		{ id: 'papers', label: 'Papers', icon: FileText, count: (currentGroup.share_count ?? 0) + (currentGroup.output_count ?? 0) },
		{ id: 'overview', label: 'Overview', icon: ChartNoAxesColumn },
		{ id: 'members', label: 'Members', icon: Users, count: currentGroup.member_count, pending: currentGroup.pending_joins ?? 0 },
		{ id: 'terms', label: 'Terms', icon: Languages },
		{ id: 'requests', label: 'Share requests', icon: Inbox, pending: currentGroup.pending_requests ?? 0 }
	] as const : [];
	function collapse(name: string) { const next = new Set(collapsed); if (next.has(name)) next.delete(name); else next.add(name); collapsed = next; }
	$: root = folders.find((folder) => folder.is_default);
	$: rows = folderTree(folders.map((folder) => folder.is_default ? { ...folder, name: $i18n.t('Default bookshelf'), paper_count: folder.direct_paper_count ?? folder.paper_count } : folder), $i18n.language).filter((row) =>
		row.folder.id === root?.id || row.ancestors.includes(root?.id ?? '')
	);
	$: if (root && root.id !== initializedRoot) {
		expanded = new Set([...expanded, root.id]);
		initializedRoot = root.id;
	}
	$: revealSelected(selected, rows);
	$: visible = rows.filter((row) => row.ancestors.every((id) => expanded.has(id)));
	$: tagStorageKey = $user?.id ? 'libraryTagOrder:' + JSON.stringify([$user.id, selectedGroup]) : '';
	function revealSelected(id: string | null, tree: typeof rows) {
		if (id === revealedSelection) return;
		const row = tree.find((item) => item.folder.id === id);
		if (id && !row) return;
		if (row) expanded = new Set([...expanded, ...row.ancestors]);
		revealedSelection = id;
	}
	function choose(id: string | null) { onSelect(id); compactOpen.set(false); }
	function toggle(id: string) { const next = new Set(expanded); if (next.has(id)) next.delete(id); else next.add(id); expanded = next; }
	const toggled = (list: string[], name: string) => list.includes(name) ? list.filter((item) => item !== name) : [...list, name];
	const rowClass = 'flex h-8 w-full min-w-0 items-center gap-1.5 rounded-md pl-[22px] pr-2 text-left text-sm hover:bg-gray-50 dark:hover:bg-gray-850';
	const activeClass = 'bg-gray-100 dark:bg-gray-850 hover:bg-gray-100';
</script>

{#snippet header(id: string, label: string, action?: Snippet)}
	<div class="group/header mt-3 flex h-7 items-center gap-1 pl-2 pr-1">
		<button type="button" class="flex min-w-0 items-center gap-1 text-xs font-medium text-gray-400 hover:text-gray-600 dark:hover:text-gray-300" aria-expanded={!collapsed.has(id)} on:click={() => collapse(id)}>
			<span class="truncate">{label}</span>
			<ChevronRight className="size-3 shrink-0 opacity-0 transition group-hover/header:opacity-100 {collapsed.has(id) ? '' : 'rotate-90'}" />
		</button>
		{#if action}<div class="ml-auto flex shrink-0 items-center">{@render action()}</div>{/if}
	</div>
{/snippet}

{#snippet tally(value: number | undefined)}
	{#if value}<span class="ml-auto shrink-0 text-xs tabular-nums text-gray-400">{value}</span>{/if}
{/snippet}

{#snippet pendingBadge(value: number, label: string)}
	<span class="ml-auto shrink-0 rounded-full bg-amber-500 px-1.5 text-[11px] leading-4 tabular-nums text-white" aria-label={label}>{value}</span>
{/snippet}

{#snippet clearTags(chosen: string[], onChange: (next: string[]) => void)}
	{#if chosen.length}<button type="button" class="rounded px-1.5 text-xs text-gray-400 hover:text-gray-600 dark:hover:text-gray-300" on:click={() => onChange([])}>{$i18n.t('Clear')}</button>{/if}
{/snippet}

{#snippet newShelf()}
	<Tooltip content={$i18n.t('New bookshelf')}><button type="button" class="rounded-md p-1 text-gray-400 hover:bg-gray-100 hover:text-gray-600 disabled:opacity-40 dark:hover:bg-gray-850" disabled={busy || !root} aria-label={$i18n.t('New bookshelf')} on:click={() => { compactOpen.set(false); onCreate(); }}><FolderPlus className="size-4" /></button></Tooltip>
{/snippet}

{#snippet personalTagsAction()}{@render clearTags(selectedTags, onTags)}{/snippet}
{#snippet groupTagsAction()}{@render clearTags(groupSelectedTags, (next) => onGroupFilter({ tags: next }))}{/snippet}
{#snippet sharerAction()}{@render clearTags(groupSharers, (next) => onGroupFilter({ sharers: next }))}{/snippet}

{#snippet notesLink()}
	<a class="{rowClass} {notes ? activeClass : ''}" aria-current={notes ? 'page' : undefined}
		href={'/library/notes' + (selectedGroup ? '?' + new URLSearchParams({ group: selectedGroup }) : '')}
		on:click={() => compactOpen.set(false)}>
		<NotebookPen class="size-[15px] shrink-0 text-gray-500 dark:text-gray-400" strokeWidth={1.75} /><span class="truncate">{$i18n.t('Notes')}</span>
	</a>
{/snippet}

<LibraryWorkspaceSidebar id="library-catalog-sidebar" {active}>
<nav class="relative flex h-full min-h-0 flex-col" aria-label={$i18n.t('Library')}>
	<div class="shrink-0 px-3 pb-1 pt-3">
		<LibraryWorkspaceTabs group={selectedGroup ?? ''} />
	</div>
	<div class="min-h-0 flex-1 overflow-y-auto px-2 pb-3 pt-2">
		{#if groupMode}
			{#if currentGroup}
				{#each groupSections as section (section.id)}
						{@const active = !notes && groupTab === section.id}
						<button type="button" class="{rowClass} {active ? activeClass : ''}" aria-current={active ? 'page' : undefined} on:click={() => { onGroupTab(section.id); compactOpen.set(false); }}>
							<svelte:component this={section.icon} class="size-[15px] shrink-0 text-gray-500 dark:text-gray-400" strokeWidth={1.75} />
							<span class="truncate">{$i18n.t(section.label)}</span>
							{#if section.id === 'papers'}<span class="ml-auto shrink-0 text-xs tabular-nums text-gray-400">{section.count}</span>
							{:else if 'pending' in section && section.pending}{@render pendingBadge(section.pending, $i18n.t(section.id === 'members' ? '{{count}} pending members' : '{{count}} pending requests', { count: section.pending }))}
							{:else if 'count' in section}{@render tally(section.count)}{/if}
						</button>
						{#if section.id === 'papers'}{@render notesLink()}{/if}
				{/each}
				{#if !notes}<div>
					{#if groupTags.length || groupSelectedTags.length}
						{@render header('group-tags', $i18n.t('Tags'), groupTagsAction)}
						{#if !collapsed.has('group-tags')}{#key selectedGroup}<LibrarySidebarTags options={groupTags} selected={groupSelectedTags}
							storageKey={tagStorageKey} {rowClass} {activeClass} onChange={(next) => onGroupFilter({ tags: next })} />{/key}{/if}
					{/if}
					{#if groupPeople.length}
						{@render header('sharers', $i18n.t('Sharer'), sharerAction)}
						{#if !collapsed.has('sharers')}
							{#each groupPeople as person (person.user_id)}
								{@const active = groupSharers.includes(person.user_id)}
								<button type="button" class="{rowClass} {active ? activeClass : ''}" aria-pressed={active} title={person.name} on:click={() => onGroupFilter({ sharers: toggled(groupSharers, person.user_id) })}>
									<ProfileImage userId={person.user_id} className="size-[15px] shrink-0" /><span class="truncate">{person.name}</span>
								</button>
							{/each}
						{/if}
					{/if}
				</div>{/if}
			{/if}
		{:else}
			<button type="button" class="{rowClass} {!notes && selected === null && !favoriteOnly ? activeClass : ''}" aria-current={!notes && selected === null && !favoriteOnly ? 'page' : undefined} on:click={() => choose(null)}>
				<LibraryIcon className="size-[15px] shrink-0 text-gray-500" /><span class="truncate">{$i18n.t('All papers')}</span>{@render tally(root?.paper_count)}
			</button>
			{@render notesLink()}
			<button type="button" class="{rowClass} {!notes && favoriteOnly ? activeClass : ''}" aria-current={!notes && favoriteOnly ? 'page' : undefined} on:click={() => { onFavorite(); compactOpen.set(false); }}>
				<Star className={'size-[15px] shrink-0 ' + (!notes && favoriteOnly ? 'text-amber-500' : 'text-gray-500')} /><span class="truncate">{$i18n.t('Favorites')}</span>
			</button>
			{@render header('shelves', $i18n.t('Bookshelves'), newShelf)}
			{#if !collapsed.has('shelves')}
				<div role="tree" aria-label={$i18n.t('Bookshelves')}>
					{#each visible as row (row.folder.id)}
						{@const active = !notes && selected === row.folder.id && !favoriteOnly}
						<div role="treeitem" tabindex="-1" aria-level={row.depth + 1} aria-expanded={row.hasChildren ? expanded.has(row.folder.id) : undefined} aria-selected={active}
							class="group flex h-8 items-center gap-0.5 rounded-md text-sm hover:bg-gray-50 dark:hover:bg-gray-850 {active || dropTarget === row.folder.id ? 'bg-gray-100 dark:bg-gray-850' : ''} {dropTarget === row.folder.id ? 'ring-1 ring-inset ring-gray-400' : ''}"
							style:padding-left={`${row.depth * 12}px`} draggable={!row.folder.is_default && !busy}
							on:dragstart={(event) => onDragStart(event, row.folder)} on:dragend={onDragEnd}
							on:dragover={(event) => { if (dragging && !busy) { event.preventDefault(); if (event.dataTransfer) event.dataTransfer.dropEffect = 'move'; dropTarget = row.folder.id; } }}
							on:dragleave={(event) => { if (!(event.relatedTarget instanceof Node) || !event.currentTarget.contains(event.relatedTarget)) dropTarget = null; }}
							on:drop|preventDefault|stopPropagation={() => { dropTarget = null; if (dragging && !busy) onDrop(row.folder); }}>
							<button type="button" class="flex size-5 shrink-0 items-center justify-center rounded text-gray-400 hover:bg-gray-100 disabled:pointer-events-none dark:hover:bg-gray-800" disabled={!row.hasChildren} aria-label={$i18n.t(expanded.has(row.folder.id) ? 'Collapse folder' : 'Expand folder')} on:click={() => toggle(row.folder.id)}>{#if row.hasChildren}<ChevronRight className={'size-3 ' + (expanded.has(row.folder.id) ? 'rotate-90' : '')} />{/if}</button>
							<button type="button" class="flex h-full min-w-0 flex-1 items-center gap-1.5 pr-1 text-left" title={row.path.join(' / ')} aria-current={active ? 'page' : undefined} on:click={() => choose(row.folder.id)}>{#if row.folder.is_default}<LibraryIcon className="size-[15px] shrink-0 text-gray-500" />{:else}<Folder className="size-[15px] shrink-0 text-gray-500" />{/if}<span class="truncate">{row.folder.name}</span>{@render tally(row.folder.paper_count)}</button>
							<WorkspaceFileMenu name={row.folder.name} directory={true} disabled={busy} baseActions={!row.folder.is_default}
								triggerLabel={'Bookshelf actions for {{name}}'} actionLabels={{ move: 'Move to bookshelf' }} portal={$compact ? '#library-catalog-sidebar' : undefined}
								extraActions={folderActions} on:action={(event) => { compactOpen.set(false); onAction(row.folder, event.detail); }} />
						</div>
					{/each}
				</div>
			{/if}
			{#if !notes && (tags.length || selectedTags.length)}
				<div>
					{@render header('tags', $i18n.t('Tags'), personalTagsAction)}
					{#if !collapsed.has('tags')}<LibrarySidebarTags options={tags} selected={selectedTags}
						storageKey={tagStorageKey} {rowClass} {activeClass} onChange={onTags} />{/if}
				</div>
			{/if}
		{/if}
	</div>
	{#if !groupMode && activeTasks}
		<div class="flex h-12 shrink-0 items-center border-t border-gray-100 px-2 dark:border-gray-850">
			<button type="button" class="flex h-8 w-full items-center gap-2 rounded-md px-2 text-left text-xs text-gray-500 hover:bg-gray-50 dark:hover:bg-gray-850" on:click={() => { compactOpen.set(false); onTasks(); }}>
				<Spinner className="size-3.5 shrink-0" /><span class="truncate">{$i18n.t('{{count}} tasks in progress', { count: activeTasks })}</span><ChevronRight className="ml-auto size-3 shrink-0" />
			</button>
		</div>
	{/if}
	{#if active && (selectedGroup || root || !foldersLoaded)}
		<div class="shrink-0">
			<LibraryStorageFooter group={selectedGroup ?? ''} refresh={currentGroup ?? storageRevision} />
		</div>
	{/if}
</nav>
</LibraryWorkspaceSidebar>
