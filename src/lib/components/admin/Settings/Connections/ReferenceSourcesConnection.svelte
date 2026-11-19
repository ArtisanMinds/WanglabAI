<script lang="ts">
	import { getContext, onMount } from 'svelte';
	import { toast } from 'svelte-sonner';
	import { WEBUI_API_BASE_URL } from '$lib/constants';
	import ConnectionCard from './ConnectionCard.svelte';
	import SensitiveInput from '$lib/components/common/SensitiveInput.svelte';
	import IconButton from '$lib/components/common/IconButton.svelte';
	import Spinner from '$lib/components/common/Spinner.svelte';
	import Pencil from '$lib/components/icons/Pencil.svelte';
	import BookOpen from '$lib/components/icons/BookOpen.svelte';
	const i18n = getContext('i18n');
	const inputClass = 'w-full min-w-0 rounded-lg border border-gray-200 bg-transparent px-2.5 py-2 text-sm text-gray-900 outline-hidden focus:border-gray-400 dark:border-gray-700 dark:text-gray-100 dark:focus:border-gray-500';
	const fieldClass = 'flex min-w-0 flex-col gap-1.5 text-xs text-gray-500 dark:text-gray-400';
	// Index names are proper names, not translated.
	const sources = [{ id: 'openalex', name: 'OpenAlex' }, { id: 'semantic_scholar', name: 'Semantic Scholar' }] as const;
	type Source = (typeof sources)[number]['id'];
	let saved: Record<string, boolean> = {};
	let keys: Record<Source, string> = { openalex: '', semantic_scholar: '' };
	let clear = new Set<Source>();
	let editing = false;
	let loading = true;
	let saving = false;
	async function request(body?: object) {
		const response = await fetch(`${WEBUI_API_BASE_URL}/configs/library/reference-sources`, {
			method: body ? 'POST' : 'GET', headers: { Authorization: `Bearer ${localStorage.token}`, 'Content-Type': 'application/json' },
			...(body ? { body: JSON.stringify(body) } : {})
		});
		const value = await response.json();
		if (!response.ok) throw new Error(typeof value.detail === 'string' ? value.detail : $i18n.t('Failed to save configuration'));
		return value;
	}
	onMount(async () => {
		try { saved = await request(); } catch (reason) { toast.error(String(reason)); } finally { loading = false; }
	});
	function edit() { keys = { openalex: '', semantic_scholar: '' }; clear = new Set(); editing = true; }
	async function save() {
		if (saving) return;
		saving = true;
		try {
			saved = await request({ openalex_key: keys.openalex, semantic_scholar_key: keys.semantic_scholar, clear: [...clear] });
			editing = false;
			toast.success($i18n.t('Connections settings updated'));
		} catch (reason) { toast.error(String(reason)); } finally { saving = false; }
	}
	$: savedCount = sources.filter((source) => saved[`${source.id}_key_saved`]).length;
</script>

<ConnectionCard>
	<div class="flex min-w-0 items-center gap-2">
		<button type="button" class="min-w-0 flex-1 text-start" aria-expanded={editing} disabled={loading || saving}
			on:click={() => { if (editing) editing = false; else edit(); }}>
			<div class="flex min-w-0 items-center gap-2">
				<BookOpen className="size-4 text-gray-500" />
				<span class="truncate text-sm font-medium">{$i18n.t('Reference abstract sources')}</span>
				<span class="size-2 shrink-0 rounded-full" class:bg-emerald-500={savedCount > 0} class:bg-gray-400={!savedCount}></span>
			</div>
		</button>
		{#if loading}<Spinner className="size-4" />{:else if !editing}
			<IconButton label={$i18n.t('Edit Connection')} on:click={edit}><Pencil className="size-4" /></IconButton>
		{/if}
	</div>
	{#if editing}
		<form class="mt-3 border-t border-gray-100 pt-3 dark:border-gray-800" on:submit|preventDefault={save}>
			<fieldset disabled={saving} class="min-w-0 space-y-3">
				<p class="text-xs text-gray-500">{$i18n.t('Crossref, arXiv and PubMed need no key. Keys raise the OpenAlex and Semantic Scholar limits; they are sent only to their own index and never to models.')}</p>
				{#each sources as source (source.id)}
					{@const isSaved = saved[`${source.id}_key_saved`] && !clear.has(source.id)}
					<div class={fieldClass}>
						<span class="flex items-center justify-between gap-2">{source.name}
							{#if saved[`${source.id}_key_saved`]}<button type="button" class="text-gray-500 underline underline-offset-2 hover:text-gray-900 dark:hover:text-gray-100"
								on:click={() => { clear.has(source.id) ? clear.delete(source.id) : clear.add(source.id); clear = clear; keys[source.id] = ''; }}>{$i18n.t(clear.has(source.id) ? 'Undo' : 'Remove')}</button>{/if}
						</span>
						<SensitiveInput id={`reference-source-${source.id}`} bind:value={keys[source.id]} required={false} readOnly={clear.has(source.id)}
							placeholder={$i18n.t(clear.has(source.id) ? 'Removed when applied' : isSaved ? 'Saved; enter a new key to replace it' : 'Optional')}
							outerClassName={inputClass} inputClassName="w-full min-w-0 bg-transparent outline-hidden" />
					</div>
				{/each}
				<div class="flex justify-end gap-2 pt-1">
					<button type="button" class="rounded-lg px-3 py-2 text-sm hover:bg-gray-100 dark:hover:bg-gray-800" on:click={() => { editing = false; }}>{$i18n.t('Cancel')}</button>
					<button type="submit" class="flex items-center gap-2 rounded-lg bg-black px-3 py-2 text-sm text-white disabled:opacity-50 dark:bg-white dark:text-black">{#if saving}<Spinner className="size-4" />{/if}{$i18n.t('Apply')}</button>
				</div>
			</fieldset>
		</form>
	{/if}
</ConnectionCard>
