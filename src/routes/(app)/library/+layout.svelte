<script lang="ts">
	import { writable, type Writable } from 'svelte/store';
	import type { i18n as I18n } from 'i18next';
	import { getContext, onMount, setContext } from 'svelte';
	import { afterNavigate, goto } from '$app/navigation';
	import { browser } from '$app/environment';
	import { toast } from 'svelte-sonner';
	import { page } from '$app/stores';
	import { config, mobile, socket, user, showSidebar, showSettings, WEBUI_NAME } from '$lib/stores';
	import type LibraryCatalog from '$lib/components/library/LibraryCatalog.svelte';
	import SidebarIcon from '$lib/components/icons/Sidebar.svelte';
	import LibraryNotifications from '$lib/components/library/LibraryNotifications.svelte';
	import SegmentedControl from '$lib/components/common/SegmentedControl.svelte';
	import Selector from '$lib/components/common/Selector.svelte';
	import { listResearchGroups, type LibraryGroup } from '$lib/apis/library';
	import { librarySidebarContext, librarySidebarDefaultWidth, librarySidebarMinWidth, librarySidebarWidthKey, type LibrarySidebarState } from '$lib/components/library/LibraryWorkspaceSidebar.svelte';
	import Tooltip from '$lib/components/common/Tooltip.svelte';
	import { writingErrorMessage } from '$lib/apis/library/writing';
	import { createWritingInvitations, writingInvitationsContext } from '$lib/stores/writingInvitations';
	const i18n = getContext<Writable<I18n>>('i18n');
	let loadedFor: string | undefined;
	let catalog: LibraryCatalog;
	let notifications: LibraryNotifications;
	const groups = writable<LibraryGroup[]>([]);
	setContext('libraryResearchGroups', groups);
	const invitations = createWritingInvitations((reason) => toast.error(writingErrorMessage(reason, $i18n)), ({ name, project_title, status }) =>
		toast.info($i18n.t(status === 'accepted' ? '{{name}} accepted your invitation to “{{title}}”' : '{{name}} declined your invitation to “{{title}}”',
			{ name, title: project_title })));
	setContext(writingInvitationsContext, invitations);
	let stopWatchingInvitations: (() => void) | undefined;
	function refreshInvitationsWhenVisible() {
		if (!document.hidden) void invitations.refresh();
	}
	let account: string | undefined;
	let groupRequest = 0;
	let mounted = false;
	const compact = mobile;
	const desktopOpen = writable(!browser || localStorage.getItem('librarySidebarOpen') !== 'false');
	const compactOpen = writable(false);
	const savedWidth = browser ? Number(localStorage.getItem(librarySidebarWidthKey)) : 0;
	const width = writable(Number.isFinite(savedWidth) && savedWidth > 0
		? Math.max(librarySidebarMinWidth, savedWidth) : librarySidebarDefaultWidth);
	const viewportLimit = () => Math.min(420, Math.max(200, window.innerWidth * 0.4));
	const maxWidth = writable(browser ? viewportLimit() : 420);
	setContext<LibrarySidebarState>(librarySidebarContext, { compact, desktopOpen, compactOpen, width, maxWidth });
	afterNavigate(({ from }) => { if (from) compactOpen.set(false); });
	$: if (!$compact) compactOpen.set(false);
	function toggleSidebar() {
		if ($compact) compactOpen.update((open) => !open);
		else {
			desktopOpen.set(!$desktopOpen);
			localStorage.setItem('librarySidebarOpen', String($desktopOpen));
		}
	}

	$: panelOpen = $compact ? $compactOpen : $desktopOpen;
	$: panelLabel = panelOpen ? 'Close library sidebar' : 'Open library sidebar';
	function resizeSidebar() {
		maxWidth.set(viewportLimit());
	}
	onMount(() => {
		window.addEventListener('resize', resizeSidebar);
		document.addEventListener('visibilitychange', refreshInvitationsWhenVisible);
		mounted = true;
		return () => {
			window.removeEventListener('resize', resizeSidebar);
			document.removeEventListener('visibilitychange', refreshInvitationsWhenVisible);
			stopWatchingInvitations?.();
			invitations.setAccount(undefined);
			groupRequest++;
		};
	});
	$: visible = $config?.features?.enable_library && $config.features.library_visible !== false;
	$: if (mounted) {
		stopWatchingInvitations?.();
		stopWatchingInvitations = $socket ? invitations.watchSocket($socket) : undefined;
	}
	$: if (mounted && account !== (visible ? $user?.id : undefined)) {
		account = visible ? $user?.id : undefined;
		invitations.setAccount(account);
		groupRequest++;
		groups.set([]);
		if (account) void refreshGroups();
	}
	$: scope = $page.url.searchParams.get('group') ?? '';
	$: writing = $page.url.pathname.startsWith('/library/tex');
	$: section = $page.url.pathname === '/library/tex/templates' ? '/library/tex/templates' :
		writing ? '/library/tex' : $page.url.pathname === '/library/notes' ? '/library/notes' : '/library';
	async function refreshGroups() {
		const request = ++groupRequest;
		try {
			const result = await listResearchGroups(localStorage.token);
			if (request !== groupRequest) return;
			groups.set(result.items);
		} catch (reason) {
			if (request === groupRequest) toast.error($i18n.t(reason instanceof Error ? reason.message : String(reason)));
		}
	}
	const destination = (path: string, group: string) => path + (group ? '?' + new URLSearchParams({ group }) : '');
	function selectScope(group: string) {
		if (group !== scope) void goto(destination(section, group), { noScroll: true, keepFocus: true });
	}
	$: atNotes = $page.route.id === '/(app)/library/notes';
	$: atCatalog = $page.route.id === '/(app)/library' || atNotes;
	$: if (atCatalog) loadedFor = $user?.id;
	setContext('libraryShareSupplementSummary', (id: string) => catalog?.shareSupplementSummary(id));
	setContext('libraryCatalogChanged', () => catalog?.markChanged());
</script>

<svelte:head><title>{$i18n.t('Library')} • {$WEBUI_NAME}</title></svelte:head>

<div class="flex h-screen max-h-[100dvh] min-w-0 flex-1 flex-col {$showSidebar ? 'md:max-w-[calc(100%-var(--sidebar-width))]' : ''}">
	{#if $config?.features?.enable_library}
		<header class="flex min-h-12 shrink-0 flex-wrap items-center gap-x-2 gap-y-1 border-b border-gray-100 px-3 py-1 dark:border-gray-850">
			<button class="rounded-lg p-1.5 hover:bg-gray-100 dark:hover:bg-gray-850 md:hidden" aria-label={$i18n.t('Open Sidebar')} on:click={() => showSidebar.set(!$showSidebar)}><SidebarIcon /></button>
			<a href={destination('/library', scope)} class="shrink-0 text-sm font-semibold">{$i18n.t('Library')}</a>
			{#if visible}
				{#if atCatalog || writing}
					<Tooltip content={$i18n.t(panelLabel)}>
						<button type="button" class="rounded-lg p-1.5 hover:bg-gray-100 dark:hover:bg-gray-850"
							aria-label={$i18n.t(panelLabel)} aria-expanded={panelOpen} aria-controls={writing ? 'library-writing-sidebar' : 'library-catalog-sidebar'}
							on:click={toggleSidebar}><SidebarIcon /></button>
					</Tooltip>
				{/if}
				{#if $groups.length === 1}
					<SegmentedControl>
						<button type="button" aria-pressed={!scope} on:click={() => selectScope('')}>{$i18n.t('My library')}</button>
						<button type="button" class="max-w-28 truncate sm:max-w-48" title={$groups[0].name} aria-pressed={scope === $groups[0].id} on:click={() => selectScope($groups[0].id)}>{$groups[0].name}</button>
					</SegmentedControl>
				{:else if $groups.length > 1}
					<div class="w-36 max-w-[40vw]"><Selector value={scope || '@personal'} items={[{ value: '@personal', label: $i18n.t('My library') }, ...$groups.map(group => ({ value: group.id, label: group.name }))]} ariaLabel={$i18n.t('Library space')} searchPlaceholder={$i18n.t('Search research groups')} onSelect={(id) => selectScope(id === '@personal' ? '' : id)} /></div>
				{/if}
				{#if $groups.length}<div class="ml-auto">{#key account}<LibraryNotifications bind:this={notifications} onPaperRead={(shareId) => catalog?.markPaperNotificationsRead(shareId)} />{/key}</div>{/if}
			{/if}
		</header>
		{#if $config?.features?.library_visible !== false}
			<main class="min-h-0 flex-1 overflow-hidden">
				{#if atCatalog || (loadedFor && loadedFor === $user?.id)}
					{#key $user?.id}
						<div hidden={!atCatalog} class="h-full">
							{#await import('$lib/components/library/LibraryCatalog.svelte') then module}
								<svelte:component this={module.default} bind:this={catalog} active={atCatalog} notes={atNotes} researchGroups={$groups} loadGroups={refreshGroups} onPaperOpened={(id) => notifications?.markPaperRead(id)} />
							{:catch reason}<p role="alert">{String(reason)}</p>{/await}
						</div>
					{/key}
				{/if}
				<slot />
			</main>
		{:else}
			<div class="m-auto space-y-3 text-center text-sm text-gray-500">
				<p>{$i18n.t('Enable Library in Settings')}</p>
				<button class="rounded-lg bg-gray-100 px-3 py-2 text-gray-900 dark:bg-gray-800 dark:text-white" on:click={() => showSettings.set({tab: 'library'})}>{$i18n.t('Open settings')}</button>
			</div>
		{/if}
	{:else}
		<div class="m-auto text-sm text-gray-500">{$i18n.t('Library is not enabled yet')}</div>
	{/if}
</div>
