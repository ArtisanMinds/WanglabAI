<script lang="ts">
	import { getContext, onMount } from 'svelte';
	import type { Writable } from 'svelte/store';
	import type { i18n as I18n } from 'i18next';
	import { Trash2, X } from 'lucide-svelte';
	import * as api from '$lib/apis/library/writing';
	import Modal from '$lib/components/common/Modal.svelte';
	import SegmentedControl from '$lib/components/common/SegmentedControl.svelte';
	import Spinner from '$lib/components/common/Spinner.svelte';

	export let show: boolean;
	export let projectId: string;
	export let projectName: string;
	export let groupName: string | undefined = undefined;
	export let onChange: (projectId: string) => void;

	const i18n = getContext<Writable<I18n>>('i18n');
	const labels = { personal: 'Personal dictionary', project: 'Project dictionary', group: 'Research group dictionary' };
	const field = 'h-9 w-full min-w-0 rounded-md border border-gray-200 bg-transparent px-2.5 text-sm dark:border-gray-750';
	let scope: api.DictionaryScope = 'project';
	let dictionary: api.WritingDictionary | undefined;
	let search = '';
	let input = '';
	let pending = false;
	let error = '';
	let requestId = 0;
	$: scopes = Object.keys(labels).filter(key => key !== 'group' || groupName !== undefined) as api.DictionaryScope[];
	$: words = (dictionary?.words ?? []).filter(word => word.toLocaleLowerCase().includes(search.trim().toLocaleLowerCase()));

	onMount(() => {
		void selectScope(scope);
		return () => { requestId++; };
	});

	async function request(action: () => Promise<api.WritingDictionary>) {
		const id = ++requestId;
		pending = true;
		error = '';
		try {
			const result = await action();
			if (id === requestId) { dictionary = result; return true; }
		} catch (reason) {
			if (id === requestId) error = api.writingErrorMessage(reason, $i18n);
		} finally {
			if (id === requestId) pending = false;
		}
		return false;
	}
	function selectScope(next: api.DictionaryScope) {
		scope = next;
		dictionary = undefined;
		search = '';
		input = '';
		return request(() => api.readDictionary(localStorage.token, projectId, next));
	}
	async function change(method: 'POST' | 'DELETE', word: string) {
		const value = word.trim();
		if (!dictionary?.editable || pending || !value) return;
		const changed = await request(async () => {
			const result = await api.changeDictionary(localStorage.token, projectId, scope, method, value);
			onChange(projectId);
			return result;
		});
		if (changed && method === 'POST') input = '';
	}
</script>

<Modal bind:show size="sm" labelledby="writing-dictionary-title">
	<div class="flex max-h-[78dvh] min-h-0 flex-col gap-3 p-5 text-sm">
		<div class="flex shrink-0 items-center justify-between gap-2">
			<h2 id="writing-dictionary-title" class="font-medium">{$i18n.t('Writing dictionaries')}</h2>
			<button type="button" aria-label={$i18n.t('Close')} class="rounded-md p-1.5 hover:bg-gray-100 dark:hover:bg-gray-850"
				on:click={() => show = false}><X size={16} /></button>
		</div>
		<SegmentedControl labelledby="writing-dictionary-title">
			{#each scopes as item}
				<button type="button" aria-pressed={scope === item} on:click={() => { if (scope !== item) void selectScope(item); }}>
					{$i18n.t(labels[item])}
				</button>
			{/each}
		</SegmentedControl>
		{#if scope !== 'personal' || (dictionary && !dictionary.editable)}
			<div class="flex items-center justify-between gap-2 text-xs text-gray-500 dark:text-gray-400">
				<span class="truncate" title={scope === 'group' ? groupName : scope === 'project' ? projectName : undefined}>
					{scope === 'group' ? groupName : scope === 'project' ? projectName : ''}
				</span>
				{#if dictionary && !dictionary.editable}<span class="shrink-0">{$i18n.t('Read-only')}</span>{/if}
			</div>
		{/if}
		{#if error}
			<div class="flex items-center justify-between gap-2">
				<p role="alert" class="break-words text-red-700 dark:text-red-300">{error}</p>
				{#if !dictionary}<button type="button" class="shrink-0 underline" on:click={() => selectScope(scope)}>{$i18n.t('Retry')}</button>{/if}
			</div>
		{/if}
		{#if dictionary}
			<input type="search" class={field} bind:value={search} aria-label={$i18n.t('Search words')} placeholder={$i18n.t('Search words')} />
			{#if dictionary.editable}
				<form class="flex items-center gap-2" on:submit|preventDefault={() => change('POST', input)}>
					<input type="text" class={field} bind:value={input} aria-label={$i18n.t('New word')} placeholder={$i18n.t('New word')}
						maxlength={200} spellcheck={false} disabled={pending} />
					<button type="submit" disabled={pending || !input.trim()} class="h-9 shrink-0 rounded-md bg-gray-100 px-3 font-medium hover:bg-gray-200 disabled:opacity-50 dark:bg-gray-850 dark:hover:bg-gray-800">
						{$i18n.t('Add')}
					</button>
				</form>
			{/if}
			<div class="min-h-0 overflow-y-auto" aria-busy={pending || undefined}>
				{#if words.length}
					<ul aria-label={$i18n.t(labels[scope])} class="divide-y divide-gray-100 dark:divide-gray-850">
						{#each words as word (word)}
							<li class="flex min-h-9 items-center justify-between gap-2">
								<span class="min-w-0 break-words">{word}</span>
								{#if dictionary.editable}
									<button type="button" disabled={pending} aria-label={$i18n.t('Delete {{name}}', { name: word })} title={$i18n.t('Delete')}
										class="shrink-0 rounded-md p-1.5 text-gray-500 hover:bg-gray-100 hover:text-red-600 disabled:opacity-50 dark:hover:bg-gray-850 dark:hover:text-red-400"
										on:click={() => change('DELETE', word)}><Trash2 size={15} /></button>
								{/if}
							</li>
						{/each}
					</ul>
				{:else}
					<p class="py-1 text-gray-500 dark:text-gray-400">{$i18n.t(search.trim() ? 'No matching words' : 'No dictionary words')}</p>
				{/if}
			</div>
		{:else if pending}
			<div class="flex items-center gap-2 text-gray-500" role="status"><Spinner className="size-4" />{$i18n.t('Loading')}</div>
		{/if}
	</div>
</Modal>
