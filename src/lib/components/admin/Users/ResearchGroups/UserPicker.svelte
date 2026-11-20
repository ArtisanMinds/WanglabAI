<script lang="ts">
	import { getContext, onDestroy, onMount } from 'svelte';
	import { toast } from 'svelte-sonner';
	import { searchUsers } from '$lib/apis/users';
	import ProfileImage from '$lib/components/chat/Messages/ProfileImage.svelte';
	import Pagination from '$lib/components/common/Pagination.svelte';
	import Search from '$lib/components/icons/Search.svelte';
	import Check from '$lib/components/icons/Check.svelte';

	type Person = { id: string; name: string; email: string };
	const i18n = getContext<any>('i18n');
	const PAGE_SIZE = 30;

	/** Chosen people, kept at the top of the list whatever the search shows. */
	export let selected: Person[] = [];
	/** Current members: listed last and not selectable. */
	export let members: string[] = [];
	/** People with a pending join request; adding them directly settles it. */
	export let pending: string[] = [];
	/** With `choosePi`, one chosen person is the PI. */
	export let choosePi = false;
	export let pi = '';

	let query = '';
	let page = 1;
	let total = 0;
	let results: Person[] = [];
	let loading = false;
	let mounted = false;
	let debouncing = false;
	let list: HTMLDivElement;
	let timer: ReturnType<typeof setTimeout>;
	let request = 0;

	async function search(query: string, page: number) {
		const current = ++request;
		loading = true;
		results = [];
		if (list) list.scrollTop = 0;
		try {
			const result = await searchUsers(localStorage.token, query, 'name', 'asc', page, {
				exclude_pending: true
			});
			if (current === request) {
				results = (result?.users ?? []).map(({ id, name, email }: Person) => ({ id, name, email }));
				total = result?.total ?? 0;
			}
		} catch (error) {
			if (current === request) toast.error(`${error}`);
		} finally {
			if (current === request) loading = false;
		}
	}
	function searchSoon(event: Event & { currentTarget: HTMLInputElement }) {
		const nextQuery = event.currentTarget.value.trim();
		clearTimeout(timer);
		request += 1;
		debouncing = true;
		loading = true;
		page = 1;
		total = 0;
		results = [];
		timer = setTimeout(() => {
			query = nextQuery;
			debouncing = false;
		}, 250);
	}

	$: if (mounted && !debouncing) void search(query, page);

	$: chosen = new Set(selected.map((person) => person.id));
	$: rest = results.filter((person) => !chosen.has(person.id));
	$: listed = [...selected, ...rest.filter((person) => !members.includes(person.id)), ...rest.filter((person) => members.includes(person.id))];

	function toggle(person: Person) {
		if (chosen.has(person.id)) {
			selected = selected.filter((item) => item.id !== person.id);
			if (pi === person.id) pi = '';
		} else selected = [...selected, person];
	}
	function makePi(person: Person) {
		if (!chosen.has(person.id)) selected = [person, ...selected];
		pi = pi === person.id ? '' : person.id;
	}

	onMount(() => { mounted = true; });
	onDestroy(() => {
		clearTimeout(timer);
		request += 1;
	});
</script>

<div class="flex h-full min-h-0 flex-col">
	<div class="flex shrink-0 items-center gap-2 rounded-lg bg-gray-50 px-3 dark:bg-gray-850">
		<Search className="size-3.5 shrink-0 text-gray-400" />
		<input class="min-w-0 flex-1 bg-transparent py-1.5 text-sm outline-none" on:input={searchSoon}
			placeholder={$i18n.t('Search by nickname, note or user group')} aria-label={$i18n.t('Search by nickname, note or user group')} />
	</div>
	<div class="mt-1 min-h-0 flex-1 overflow-y-auto" aria-busy={loading} bind:this={list}>
		{#each listed as person (person.id)}
			{@const member = members.includes(person.id)}
			{@const on = chosen.has(person.id)}
			<div class="flex h-9 items-center gap-2.5 rounded-lg px-2 text-sm {on ? 'bg-gray-50 dark:bg-gray-850/60' : ''}">
				<button type="button" class="flex min-w-0 flex-1 items-center gap-2.5 text-left disabled:cursor-default" disabled={member}
					aria-pressed={on} on:click={() => toggle(person)}>
					<span class="flex size-4 shrink-0 items-center justify-center rounded border {on ? 'border-gray-900 bg-gray-900 text-white dark:border-white dark:bg-white dark:text-gray-900' : 'border-gray-300 dark:border-gray-600'} {member ? 'opacity-30' : ''}">
						{#if on}<Check className="size-3" strokeWidth="3" />{/if}
					</span>
					<ProfileImage userId={person.id} className="size-5 shrink-0" />
					<span class="truncate {member ? 'text-gray-400' : ''}">{person.name}</span>
					<span class="truncate text-xs text-gray-500">{person.email}</span>
				</button>
				{#if member}
					<span class="shrink-0 text-xs text-gray-400">{$i18n.t('Member')}</span>
				{:else if pending.includes(person.id)}
					<span class="shrink-0 text-xs text-amber-600 dark:text-amber-400">{$i18n.t('Awaiting review')}</span>
				{:else if choosePi}
					<button type="button" aria-pressed={pi === person.id}
						class="shrink-0 rounded-md px-2 py-0.5 text-xs {pi === person.id ? 'bg-gray-900 text-white dark:bg-white dark:text-gray-900' : 'text-gray-500 hover:bg-gray-100 dark:hover:bg-gray-800'}"
						on:click={() => makePi(person)}>PI</button>
				{/if}
			</div>
		{:else}
			{#if !loading}<p class="px-2 py-6 text-center text-xs text-gray-500">{$i18n.t('No users were found.')}</p>{/if}
		{/each}
	</div>
	{#if total > PAGE_SIZE}
		<div class="shrink-0">
			<Pagination bind:page count={total} perPage={PAGE_SIZE} compact />
		</div>
	{/if}
</div>
