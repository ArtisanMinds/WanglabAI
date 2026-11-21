<script lang="ts">
	import type { Writable } from 'svelte/store';
	import type { i18n as I18n } from 'i18next';
	import { getContext, setContext } from 'svelte';
	import { page } from '$app/stores';
	import { config, user, showSidebar, showSettings, WEBUI_NAME } from '$lib/stores';
	import type LibraryCatalog from '$lib/components/library/LibraryCatalog.svelte';
	import SidebarIcon from '$lib/components/icons/Sidebar.svelte';
	import LibraryNotifications from '$lib/components/library/LibraryNotifications.svelte';
	const i18n = getContext<Writable<I18n>>('i18n');
	let loadedFor: string | undefined;
	let catalog: LibraryCatalog;
	$: atCatalog = $page.route.id === '/(app)/library';
	$: if (atCatalog) loadedFor = $user?.id;
	setContext('libraryShareSupplementSummary', (id: string) => catalog?.shareSupplementSummary(id));
	setContext('libraryCatalogChanged', () => catalog?.markChanged());
</script>

<svelte:head><title>{$i18n.t('Library')} • {$WEBUI_NAME}</title></svelte:head>

<div class="flex h-screen max-h-[100dvh] min-w-0 flex-1 flex-col {$showSidebar ? 'md:max-w-[calc(100%-var(--sidebar-width))]' : ''}">
	{#if $config?.features?.enable_library}
		<header class="flex h-12 shrink-0 items-center gap-2 border-b border-gray-100 px-3 dark:border-gray-850">
			<button class="rounded-lg p-1.5 hover:bg-gray-100 dark:hover:bg-gray-850 md:hidden" aria-label={$i18n.t('Open Sidebar')} on:click={() => showSidebar.set(!$showSidebar)}><SidebarIcon /></button>
			<a href="/library" class="text-sm font-semibold">{$i18n.t('Library')}</a>
			{#if $config?.features?.library_visible !== false}<div class="ml-auto"><LibraryNotifications /></div>{/if}
		</header>
		{#if $config?.features?.library_visible !== false}
			<main class="min-h-0 flex-1 overflow-hidden">
				{#if atCatalog || (loadedFor && loadedFor === $user?.id)}
					{#key $user?.id}
						<div hidden={!atCatalog} class="h-full">
							{#await import('$lib/components/library/LibraryCatalog.svelte') then module}
								<svelte:component this={module.default} bind:this={catalog} active={atCatalog} />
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
