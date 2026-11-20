<script lang="ts">
	import { getContext } from 'svelte';
	import { toast } from 'svelte-sonner';
	import { createResearchGroup, getResearchGroupOptions, type ResearchGroupDetail } from '$lib/apis/library';
	import Modal from '$lib/components/common/Modal.svelte';
	import Selector from '$lib/components/common/Selector.svelte';
	import SegmentedControl from '$lib/components/common/SegmentedControl.svelte';
	import Spinner from '$lib/components/common/Spinner.svelte';
	import XMark from '$lib/components/icons/XMark.svelte';
	import UserPicker from './UserPicker.svelte';
	import ResearchGroupFields from './ResearchGroupFields.svelte';

	const i18n = getContext<any>('i18n');

	export let show = false;
	export let onCreated: (group: ResearchGroupDetail) => void = () => {};
	export let onOpen: (id: string) => void;

	let source: 'new' | 'existing' = 'new';
	let name = '';
	let section = '';
	let description = '';
	let groupId = '';
	let researchGroups: { value: string; label: string }[] = [];
	let selected: { id: string; name: string; email: string }[] = [];
	let pi = '';
	let saving = false;

	$: if (show) reset();
	function reset() {
		source = 'new'; name = ''; section = ''; description = ''; groupId = ''; selected = []; pi = ''; saving = false;
	}
	async function chooseExisting() {
		source = 'existing';
		try { researchGroups = (await getResearchGroupOptions(localStorage.token)).items; }
		catch (error) { toast.error($i18n.t(String((error as Error)?.message ?? error))); }
	}

	$: piName = selected.find((person) => person.id === pi)?.name ?? '';
	$: ready = source === 'new' ? Boolean(pi && name.trim()) : Boolean(groupId);

	async function submit() {
		if (!ready || saving) return;
		if (source === 'existing') { show = false; onOpen(groupId); return; }
		saving = true;
		try {
			const others = selected.map((person) => person.id).filter((id) => id !== pi);
			const group = await createResearchGroup(localStorage.token, { name: name.trim(), section, description, pi_id: pi, user_ids: others });
			show = false;
			onCreated(group);
		} catch (error) {
			toast.error($i18n.t(String((error as Error)?.message ?? error)));
		} finally {
			saving = false;
		}
	}

</script>

<Modal size="lg" bind:show>
	<form class="flex {source === 'new' ? 'h-[min(34rem,85dvh)]' : ''} flex-col px-5 pb-4 pt-4 dark:text-gray-200" on:submit|preventDefault={submit}>
		<div class="mb-3 flex items-center justify-between">
			<h2 class="text-lg font-medium">{$i18n.t(source === 'new' ? 'Create research group' : 'Existing research group')}</h2>
			<button type="button" class="rounded-lg p-1 hover:bg-gray-100 dark:hover:bg-gray-850" aria-label={$i18n.t('Close')} on:click={() => (show = false)}>
				<XMark className="size-5" />
			</button>
		</div>
		<div class="mb-3 flex w-full max-w-72 flex-col">
			<SegmentedControl>
				<button class="flex-1" type="button" aria-pressed={source === 'new'} on:click={() => (source = 'new')}>{$i18n.t('New group')}</button>
				<button class="flex-1" type="button" aria-pressed={source === 'existing'} on:click={chooseExisting}>{$i18n.t('Existing research group')}</button>
			</SegmentedControl>
		</div>
		<div class="flex min-h-0 flex-1 flex-col gap-5 overflow-y-auto md:flex-row">
			{#if source === 'new'}
			<div class="flex shrink-0 flex-col gap-3 md:w-72">
				<ResearchGroupFields bind:name bind:section bind:description />
			</div>
			<div class="flex min-h-48 flex-1 flex-col">
				<div class="mb-1.5 flex h-5 items-center justify-between text-xs text-gray-500">
					<span>{$i18n.t('Research group members')}</span>
					<span class="tabular-nums">{$i18n.t('{{count}} selected', { count: selected.length })}</span>
				</div>
				<div class="min-h-48 flex-1"><UserPicker bind:selected bind:pi choosePi /></div>
			</div>
			{:else}
				<div class="w-full">
					<Selector bind:value={groupId} items={researchGroups} placeholder={$i18n.t('Choose a research group')}
						searchPlaceholder={$i18n.t('Search research groups')} ariaLabel={$i18n.t('Research group')} />
				</div>
			{/if}
		</div>
		<div class="mt-3 flex items-center justify-end gap-3 text-sm">
			{#if source === 'new'}<span class="truncate text-xs {pi ? 'text-gray-500' : 'text-amber-600 dark:text-amber-400'}">{pi ? `PI · ${piName}` : $i18n.t('Choose a PI')}</span>{/if}
			<button type="submit" disabled={!ready || saving}
				class="flex items-center gap-2 rounded-full bg-black px-3.5 py-1.5 font-medium text-white transition hover:bg-gray-900 disabled:opacity-40 dark:bg-white dark:text-black dark:hover:bg-gray-100">
				{$i18n.t(source === 'new' ? 'Create' : 'Open')}{#if saving}<Spinner className="size-3.5" />{/if}
			</button>
		</div>
	</form>
</Modal>
