<script lang="ts">
	import { getContext, onMount, type Snippet } from 'svelte';
	import type { Writable } from 'svelte/store';
	import type { i18n as I18n } from 'i18next';
	import LibraryIcon from '$lib/components/icons/ArchiveBox.svelte';
	import LibraryStorageFooter from './LibraryStorageFooter.svelte';
	import Folder from '$lib/components/icons/Folder.svelte';
	import FolderPlus from '$lib/components/icons/NewFolderAlt.svelte';
	import Star from '$lib/components/icons/Star.svelte';
	import SegmentedControl from '$lib/components/common/SegmentedControl.svelte';
	import UserGroup from '$lib/components/icons/UserGroup.svelte';
	import ChevronRight from '$lib/components/icons/ChevronRight.svelte';
	import ChevronDown from '$lib/components/icons/ChevronDown.svelte';
	import Spinner from '$lib/components/common/Spinner.svelte';
	import PanelResizeHandle from '$lib/components/common/PanelResizeHandle.svelte';
	import ProfileImage from '$lib/components/chat/Messages/ProfileImage.svelte';
	import { FileText, ChartNoAxesColumn, Users, Languages, Inbox } from 'lucide-svelte';
	import { folderTree } from '$lib/utils/folderTree';
	import type { LibraryFolder, LibraryGroup } from '$lib/apis/library';
	import WorkspaceFileMenu from '$lib/components/projects/WorkspaceFileMenu.svelte';
	import Tooltip from '$lib/components/common/Tooltip.svelte';
	type GroupTab = 'papers' | 'overview' | 'members' | 'terms' | 'requests';
	type Facet = { name: string; count: number };
	export let folders: LibraryFolder[] = [];
	export let selected: string | null = null;
	export let busy = false;
	export let dropTarget: string | null = null;
	export let dragging = false;
	export let favoriteOnly = false;
	export let tags: Facet[] = [];
	export let selectedTags: string[] = [];
	export let activeTasks = 0;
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
	export let onGroup: (id: string) => void = () => {};
	export let onGroupTab: (tab: GroupTab) => void = () => {};
	export let onGroupFilter: (next: { tags?: string[]; sharers?: string[] }) => void = () => {};
	export let onLibrary: () => void = () => {};
	export let onGroups: () => void = () => {};
	const i18n = getContext<Writable<I18n>>('i18n');
	const folderActions = [{ id: 'create', label: 'New sub-bookshelf', icon: FolderPlus }];
	const TAG_LIMIT = 12;
	let expanded = new Set<string>();
	let collapsed = new Set<string>();
	let allTags = false;
	let mobileOpen = false;
	// Many research groups: a search box beyond eight, and sections that fold away.
	let groupQuery = '';
	let folded = new Set<string>();
	let folderWidth = 224;
	let maxFolderWidth = 420;
	let initializedRoot: string | null = null;
	let revealedSelection: string | null | undefined;
	onMount(() => {
		maxFolderWidth = Math.min(420, Math.max(200, window.innerWidth * 0.4));
		const saved = Number(localStorage.getItem('libraryFolderWidth'));
		if (saved) folderWidth = Math.min(maxFolderWidth, Math.max(180, saved));
		const onResize = () => {
			maxFolderWidth = Math.min(420, Math.max(200, window.innerWidth * 0.4));
			folderWidth = Math.min(folderWidth, maxFolderWidth);
		};
		window.addEventListener('resize', onResize);
		return () => window.removeEventListener('resize', onResize);
	});
	$: groupMode = Boolean(selectedGroup);
	$: totalUnread = researchGroups.reduce((sum, group) => sum + (group.unread ?? 0), 0);
	$: currentGroup = researchGroups.find((group) => group.id === selectedGroup);
	$: groupNeedle = groupQuery.trim().toLowerCase();
	$: matchingGroups = groupNeedle ? researchGroups.filter((group) => `${group.name} ${group.section ?? ''}`.toLowerCase().includes(groupNeedle)) : researchGroups;
	$: sections = [...new Set(matchingGroups.map((group) => group.section || ''))].map((name) => ({ name, groups: matchingGroups.filter((group) => (group.section || '') === name) }));
	$: groupSections = currentGroup ? [
		{ id: 'papers', label: 'Papers', icon: FileText, count: (currentGroup.share_count ?? 0) + (currentGroup.output_count ?? 0), unread: currentGroup.unread ?? 0 },
		{ id: 'overview', label: 'Overview', icon: ChartNoAxesColumn },
		{ id: 'members', label: 'Members', icon: Users, count: currentGroup.member_count, pending: currentGroup.pending_joins ?? 0 },
		{ id: 'terms', label: 'Terms', icon: Languages },
		{ id: 'requests', label: 'Share requests', icon: Inbox, pending: currentGroup.pending_requests ?? 0 }
	] as const : [];
	function fold(name: string) { const next = new Set(folded); if (next.has(name)) next.delete(name); else next.add(name); folded = next; }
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
	$: shownTags = visibleTags(tags, selectedTags, allTags);
	$: shownGroupTags = visibleTags(groupTags, groupSelectedTags, allTags);
	function visibleTags(options: Facet[], chosen: string[], showAll: boolean) {
		const available = showAll ? options : options.filter((tag, index) => index < TAG_LIMIT || chosen.includes(tag.name));
		const names = new Set(options.map((tag) => tag.name));
		return [...available, ...chosen.filter((name) => !names.has(name)).map((name) => ({ name, count: 0 }))];
	}
	function revealSelected(id: string | null, tree: typeof rows) {
		if (id === revealedSelection) return;
		const row = tree.find((item) => item.folder.id === id);
		if (id && !row) return;
		if (row) expanded = new Set([...expanded, ...row.ancestors]);
		revealedSelection = id;
	}
	$: currentName = groupMode ? currentGroup?.name ?? $i18n.t('Research groups') : favoriteOnly ? $i18n.t('Favorites')
		: selected ? rows.find((row) => row.folder.id === selected)?.folder.name ?? $i18n.t('Bookshelves') : $i18n.t('All papers');
	function choose(id: string | null) { onSelect(id); mobileOpen = false; }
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

{#snippet badge(value: number, tone: 'amber' | 'blue', label: string)}
	<span class="ml-auto shrink-0 rounded-full px-1.5 text-[11px] leading-4 tabular-nums text-white {tone === 'amber' ? 'bg-amber-500' : 'bg-blue-500'}" aria-label={label}>{value}</span>
{/snippet}

{#snippet tagRows(list: Facet[], total: number, chosen: string[], onChange: (next: string[]) => void)}
	{#each list as tag (tag.name)}
		{@const active = chosen.includes(tag.name)}
		<button type="button" class="{rowClass} {active ? activeClass : ''}" aria-pressed={active} title={tag.name} on:click={() => onChange(toggled(chosen, tag.name))}>
			<span class="mx-[3.5px] size-2 shrink-0 rounded-full {active ? 'bg-blue-500' : 'border border-gray-300 dark:border-gray-600'}"></span>
			<span class="truncate">{tag.name}</span>
		</button>
	{/each}
	{#if total > TAG_LIMIT}
		<button type="button" class="flex h-7 w-full items-center pl-[22px] text-left text-xs text-gray-400 hover:text-gray-600 dark:hover:text-gray-300" on:click={() => allTags = !allTags}>{$i18n.t(allTags ? 'Show less' : 'More')}</button>
	{/if}
{/snippet}

{#snippet clearTags(chosen: string[], onChange: (next: string[]) => void)}
	{#if chosen.length}<button type="button" class="rounded px-1.5 text-xs text-gray-400 hover:text-gray-600 dark:hover:text-gray-300" on:click={() => onChange([])}>{$i18n.t('Clear')}</button>{/if}
{/snippet}

{#snippet newShelf()}
	<Tooltip content={$i18n.t('New bookshelf')}><button type="button" class="rounded-md p-1 text-gray-400 hover:bg-gray-100 hover:text-gray-600 disabled:opacity-40 dark:hover:bg-gray-850" disabled={busy || !root} aria-label={$i18n.t('New bookshelf')} on:click={onCreate}><FolderPlus className="size-4" /></button></Tooltip>
{/snippet}

{#snippet personalTagsAction()}{@render clearTags(selectedTags, onTags)}{/snippet}
{#snippet groupTagsAction()}{@render clearTags(groupSelectedTags, (next) => onGroupFilter({ tags: next }))}{/snippet}
{#snippet sharerAction()}{@render clearTags(groupSharers, (next) => onGroupFilter({ sharers: next }))}{/snippet}

<nav class="library-folders relative flex min-h-0 shrink-0 flex-col border-b border-gray-100 md:border-b-0 md:border-r dark:border-gray-850" style:--folder-width={`${folderWidth}px`} aria-label={$i18n.t('Library')}>
	{#if researchGroups.length}
		<div class="library-spaces shrink-0 px-3 pt-3 md:pb-1">
			<SegmentedControl>
				<button type="button" aria-pressed={!groupMode} on:click={() => { if (groupMode) onLibrary(); }}>{$i18n.t('My library')}</button>
				<button type="button" aria-pressed={groupMode} on:click={() => { if (!groupMode) { onGroups(); mobileOpen = false; } }}>{$i18n.t('Research groups')}{#if !groupMode && totalUnread}<span class="ml-1.5 rounded-full bg-blue-500 px-1.5 text-[10px] tabular-nums text-white" aria-label={$i18n.t('{{count}} unread', { count: totalUnread })}>{totalUnread}</span>{/if}</button>
			</SegmentedControl>
		</div>
	{/if}
	<button type="button" class="flex h-11 shrink-0 items-center gap-2 px-3 text-left text-sm md:hidden" aria-expanded={mobileOpen} on:click={() => mobileOpen = !mobileOpen}>
		<span class="truncate">{currentName}</span>
		<ChevronDown className="ml-auto size-3.5 shrink-0" />
	</button>
	<div class="min-h-0 max-h-[70dvh] flex-col overflow-y-auto px-2 pb-3 md:flex md:max-h-none md:flex-1 md:pt-2" class:hidden={!mobileOpen} class:flex={mobileOpen}>
		{#if groupMode}
			{#if researchGroups.length > 1}
				{#if researchGroups.length > 8}
					<div class="shrink-0 pb-2"><input type="search" bind:value={groupQuery} aria-label={$i18n.t('Search research groups')} placeholder={$i18n.t('Search research groups')} class="w-full rounded-lg bg-gray-50 px-2.5 py-1.5 text-xs outline-none dark:bg-gray-850" /></div>
				{/if}
				{#each sections as section (section.name)}
					{@const open = groupNeedle || sections.length < 2 || !folded.has(section.name) || section.groups.some((group) => group.id === selectedGroup)}
					{#if sections.length > 1}
						{@const waiting = section.groups.reduce((sum, group) => sum + (group.unread ?? 0) + (group.pending_joins ?? 0) + (group.pending_requests ?? 0), 0)}
						<button type="button" class="mt-3 flex h-7 w-full items-center gap-1 pl-2 pr-1 text-left text-xs font-medium text-gray-400 first:mt-0 hover:text-gray-600 dark:hover:text-gray-300" aria-expanded={Boolean(open)} on:click={() => fold(section.name)}>
							<span class="truncate">{section.name || $i18n.t('Research groups')}</span><ChevronRight className={'size-3 shrink-0 ' + (open ? 'rotate-90' : '')} />
							{#if !open && waiting}<span class="ml-auto size-1.5 shrink-0 rounded-full bg-blue-500"></span>{/if}
						</button>
					{:else}
						<div class="flex h-7 items-center pl-2 text-xs font-medium text-gray-400">{section.name || $i18n.t('Research groups')}</div>
					{/if}
					{#if open}
						<ul aria-label={section.name || $i18n.t('Research groups')}>
							{#each section.groups as group (group.id)}
								{@const active = selectedGroup === group.id}
								{@const waiting = (group.pending_joins ?? 0) + (group.pending_requests ?? 0)}
								<li><button type="button" class="{rowClass} !pl-2 {active ? activeClass : ''}" aria-current={active ? 'page' : undefined} title={group.name} on:click={() => { onGroup(group.id); mobileOpen = false; }}>
									<UserGroup className="size-[15px] shrink-0 text-gray-500 dark:text-gray-400" /><span class="truncate">{group.name}</span>
									{#if group.unread}{@render badge(group.unread, 'blue', $i18n.t('{{count}} unread', { count: group.unread }))}
									{:else if waiting}<span class="ml-auto size-1.5 shrink-0 rounded-full bg-amber-500"></span>
									{:else}{@render tally(group.share_count)}{/if}
								</button></li>
							{/each}
						</ul>
					{/if}
				{:else}<p class="px-2 py-3 text-xs text-gray-500">{$i18n.t('No results found')}</p>{/each}
			{/if}
			{#if currentGroup}
				<div class="hidden md:block">
					<div class="flex h-7 items-center gap-1.5 pl-2 text-xs font-medium text-gray-400 {researchGroups.length > 1 ? 'mt-3' : ''}" title={currentGroup.name}>
						{#if researchGroups.length === 1}<UserGroup className="size-3.5 shrink-0" />{/if}<span class="truncate">{currentGroup.name}</span>
					</div>
					{#each groupSections as section (section.id)}
						{@const active = groupTab === section.id}
						<button type="button" class="{rowClass} {active ? activeClass : ''}" aria-current={active ? 'page' : undefined} on:click={() => onGroupTab(section.id)}>
							<svelte:component this={section.icon} class="size-[15px] shrink-0 text-gray-500 dark:text-gray-400" strokeWidth={1.75} />
							<span class="truncate">{$i18n.t(section.label)}</span>
							{#if 'unread' in section && section.unread}{@render badge(section.unread, 'blue', $i18n.t('{{count}} unread', { count: section.unread }))}
							{:else if 'pending' in section && section.pending}{@render badge(section.pending, 'amber', $i18n.t(section.id === 'members' ? '{{count}} pending members' : '{{count}} pending requests', { count: section.pending }))}
							{:else if 'count' in section}{@render tally(section.count)}{/if}
						</button>
					{/each}
					{#if shownGroupTags.length}
						{@render header('group-tags', $i18n.t('Tags'), groupTagsAction)}
						{#if !collapsed.has('group-tags')}{@render tagRows(shownGroupTags, groupTags.length, groupSelectedTags, (next) => onGroupFilter({ tags: next }))}{/if}
					{/if}
					{#if groupPeople.length}
						{@render header('sharers', $i18n.t('Shared by'), sharerAction)}
						{#if !collapsed.has('sharers')}
							{#each groupPeople as person (person.user_id)}
								{@const active = groupSharers.includes(person.user_id)}
								<button type="button" class="{rowClass} {active ? activeClass : ''}" aria-pressed={active} title={person.name} on:click={() => onGroupFilter({ sharers: toggled(groupSharers, person.user_id) })}>
									<ProfileImage userId={person.user_id} className="size-[15px] shrink-0" /><span class="truncate">{person.name}</span>
								</button>
							{/each}
						{/if}
					{/if}
				</div>
			{/if}
		{:else}
			<button type="button" class="{rowClass} {selected === null && !favoriteOnly ? activeClass : ''}" aria-current={selected === null && !favoriteOnly ? 'page' : undefined} on:click={() => choose(null)}>
				<LibraryIcon className="size-[15px] shrink-0 text-gray-500" /><span class="truncate">{$i18n.t('All papers')}</span>{@render tally(root?.paper_count)}
			</button>
			<button type="button" class="{rowClass} {favoriteOnly ? activeClass : ''}" aria-current={favoriteOnly ? 'page' : undefined} on:click={() => { onFavorite(); mobileOpen = false; }}>
				<Star className={'size-[15px] shrink-0 ' + (favoriteOnly ? 'text-amber-500' : 'text-gray-500')} /><span class="truncate">{$i18n.t('Favorites')}</span>
			</button>
			{@render header('shelves', $i18n.t('Bookshelves'), newShelf)}
			{#if !collapsed.has('shelves')}
				<div role="tree" aria-label={$i18n.t('Bookshelves')}>
					{#each visible as row (row.folder.id)}
						{@const active = selected === row.folder.id && !favoriteOnly}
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
								triggerLabel={'Bookshelf actions for {{name}}'} actionLabels={{ move: 'Move to bookshelf' }}
								extraActions={folderActions} on:action={(event) => onAction(row.folder, event.detail)} />
						</div>
					{/each}
				</div>
			{/if}
			{#if shownTags.length}
				<div class="hidden md:block">
					{@render header('tags', $i18n.t('Tags'), personalTagsAction)}
					{#if !collapsed.has('tags')}{@render tagRows(shownTags, tags.length, selectedTags, onTags)}{/if}
				</div>
			{/if}
		{/if}
	</div>
	{#if !groupMode && activeTasks}
		<div class="hidden h-12 shrink-0 items-center border-t border-gray-100 px-2 md:flex dark:border-gray-850">
			<button type="button" class="flex h-8 w-full items-center gap-2 rounded-md px-2 text-left text-xs text-gray-500 hover:bg-gray-50 dark:hover:bg-gray-850" on:click={onTasks}>
				<Spinner className="size-3.5 shrink-0" /><span class="truncate">{$i18n.t('{{count}} tasks in progress', { count: activeTasks })}</span><ChevronRight className="ml-auto size-3 shrink-0" />
			</button>
		</div>
	{/if}
	{#if groupMode ? currentGroup?.storage_limit : root}
		<div class="shrink-0 md:block" class:hidden={!mobileOpen}>
			<LibraryStorageFooter group={groupMode ? currentGroup : null} {folders} />
		</div>
	{/if}
	<div class="absolute inset-y-0 right-0 hidden md:block">
		<PanelResizeHandle value={folderWidth} min={180} max={maxFolderWidth} defaultValue={224}
			label={$i18n.t('Resize sidebar')} onResize={(value) => folderWidth = value}
			onCommit={(value) => localStorage.setItem('libraryFolderWidth', String(value))} />
	</div>
</nav>

<style>
	@media (min-width: 768px) {
		.library-folders { width: var(--folder-width); }
	}
	.library-spaces :global(.segmented) { display: flex; }
	.library-spaces :global(.segmented button) { flex: 1 1 0; display: inline-flex; align-items: center; justify-content: center; }
</style>
