<script lang="ts">
	import { getContext, onDestroy, onMount } from 'svelte';
	import { toast } from 'svelte-sonner';
	import { goto } from '$app/navigation';
	import { page } from '$app/stores';
	import { user } from '$lib/stores';
	import { formatFileSize } from '$lib/utils';
	import { listResearchGroupOverview, type ResearchGroupDetail, type ResearchGroupOverviewItem } from '$lib/apis/library';
	import Pagination from '$lib/components/common/Pagination.svelte';
	import Spinner from '$lib/components/common/Spinner.svelte';
	import Plus from '$lib/components/icons/Plus.svelte';
	import Search from '$lib/components/icons/Search.svelte';
	import XMark from '$lib/components/icons/XMark.svelte';
	import ResearchGroupModal from './ResearchGroups/ResearchGroupModal.svelte';
	import CreateResearchGroupModal from './ResearchGroups/CreateResearchGroupModal.svelte';

	const i18n = getContext<any>('i18n');
	const PAGE = 30;

	let items: ResearchGroupOverviewItem[] | null = null;
	let total = 0;
	let pageNumber = 1;
	let query = '';
	let timer: ReturnType<typeof setTimeout>;
	let request = 0;
	let openId = '';
	let showGroup = false;
	let showCreate = false;

	async function load() {
		const current = ++request;
		try {
			const result = await listResearchGroupOverview(localStorage.token, query, (pageNumber - 1) * PAGE, PAGE);
			if (current === request) { items = result.items; total = result.total; }
		} catch (error) {
			if (current === request) { items = items ?? []; toast.error($i18n.t(String((error as Error)?.message ?? error))); }
		}
	}
	const searchSoon = () => { clearTimeout(timer); timer = setTimeout(() => { pageNumber = 1; void load(); }, 250); };
	$: if (pageNumber) void load();

	function openGroup(id: string) {
		openId = id;
		showGroup = true;
	}
	// Links from the Groups tab and the user editor open a group with ?id=.
	$: linked = $page.url.searchParams.get('id');
	$: if (linked) {
		openGroup(linked);
		void goto('/admin/users/research-groups', { replaceState: true, noScroll: true, keepFocus: true });
	}
	function created(group: ResearchGroupDetail) {
		query = ''; pageNumber = 1; void load();
		openGroup(group.id);
	}

	onMount(() => { if ($user?.role !== 'admin') void goto('/'); });
	onDestroy(() => clearTimeout(timer));

	const cell = 'px-3 py-2.5';
</script>

<ResearchGroupModal bind:show={showGroup} groupId={openId} onChanged={load} />
<CreateResearchGroupModal bind:show={showCreate} onCreated={created} onOpen={openGroup} />

<div class="mt-1.5 mb-3 flex items-center justify-between gap-2 px-1">
	<div class="flex items-center gap-2 px-0.5 text-xl font-medium">
		<span>{$i18n.t('Research groups')}</span>
		<span class="text-lg text-gray-500">{total}</span>
	</div>
	<button type="button" class="flex items-center gap-1 rounded-xl bg-black px-2 py-1.5 text-xs font-medium text-white transition dark:bg-white dark:text-black"
		on:click={() => (showCreate = true)}>
		<Plus className="size-3" strokeWidth="2.5" /><span class="hidden md:block">{$i18n.t('Create research group')}</span>
	</button>
</div>

<div class="rounded-3xl border border-gray-100/30 bg-white py-2 dark:border-gray-850/30 dark:bg-gray-900">
	<div class="flex items-center px-3.5 py-0.5">
		<div class="ml-1 mr-3"><Search className="size-3.5" /></div>
		<input class="w-full bg-transparent py-1 text-sm outline-hidden" bind:value={query} on:input={searchSoon}
			placeholder={$i18n.t('Search research groups')} aria-label={$i18n.t('Search research groups')} />
		{#if query}
			<button type="button" class="rounded-full p-0.5 hover:bg-gray-100 dark:hover:bg-gray-850" aria-label={$i18n.t('Clear search')}
				on:click={() => { query = ''; searchSoon(); }}><XMark className="size-3" strokeWidth="2" /></button>
		{/if}
	</div>

	{#if items === null}
		<div class="flex h-40 items-center justify-center"><Spinner className="size-5" /></div>
	{:else if items.length}
		<div class="mt-1 overflow-x-auto px-2">
			<table class="w-full min-w-[52rem] text-left text-sm">
				<thead class="text-xs text-gray-500">
					<tr>
						<th class="{cell} font-medium">{$i18n.t('Name')}</th>
						<th class="{cell} font-medium">{$i18n.t('Research group section')}</th>
						<th class="{cell} font-medium">PI</th>
						<th class="{cell} text-right font-medium">{$i18n.t('Manager')}</th>
						<th class="{cell} text-right font-medium">{$i18n.t('Members')}</th>
						<th class="{cell} text-right font-medium">{$i18n.t('Shared')}</th>
						<th class="{cell} text-right font-medium">{$i18n.t('Group papers')}</th>
						<th class="{cell} text-right font-medium">{$i18n.t('Storage')}</th>
						<th class="{cell} text-right font-medium">{$i18n.t('Join requests')}</th>
					</tr>
				</thead>
				<tbody>
					{#each items as item (item.id)}
						<tr class="cursor-pointer border-t border-gray-50 transition hover:bg-gray-50 dark:border-gray-850/60 dark:hover:bg-gray-850/50 {item.enabled ? '' : 'text-gray-400 dark:text-gray-500'}"
							on:click={() => openGroup(item.id)}>
							<td class="{cell} max-w-64">
								<button type="button" class="flex min-w-0 max-w-full items-center gap-2 text-left font-medium" on:click|stopPropagation={() => openGroup(item.id)}>
									<span class="truncate">{item.name}</span>
									{#if !item.enabled}<span class="shrink-0 text-xs font-normal">{$i18n.t('Disabled')}</span>{/if}
								</button>
							</td>
							<td class="{cell} max-w-40 truncate text-gray-500">{item.section || '–'}</td>
							<td class="{cell} max-w-40 truncate">
								{#if item.main_manager_name}{item.main_manager_name}{:else}<span class="text-amber-600 dark:text-amber-400">{$i18n.t('No PI')}</span>{/if}
							</td>
							<td class="{cell} text-right tabular-nums">{item.manager_count}</td>
							<td class="{cell} text-right tabular-nums">{item.member_count}</td>
							<td class="{cell} text-right tabular-nums">{item.share_count}</td>
							<td class="{cell} text-right tabular-nums">{item.output_count}</td>
							<td class="{cell} whitespace-nowrap text-right tabular-nums text-gray-500">{formatFileSize(item.storage_used)} / {formatFileSize(item.storage_limit)}</td>
							<td class="{cell} text-right tabular-nums">
								{#if item.pending_joins}
									<span class="rounded-full bg-amber-100 px-2 py-0.5 text-xs font-medium text-amber-700 dark:bg-amber-500/15 dark:text-amber-300">{item.pending_joins}</span>
								{:else}<span class="text-gray-400">–</span>{/if}
							</td>
						</tr>
					{/each}
				</tbody>
			</table>
		</div>
		{#if total > PAGE}<div class="px-3"><Pagination bind:page={pageNumber} count={total} perPage={PAGE} /></div>{/if}
	{:else}
		<p class="py-16 text-center text-xs text-gray-500">{$i18n.t(query ? 'No research groups found' : 'No research groups yet')}</p>
	{/if}
</div>
