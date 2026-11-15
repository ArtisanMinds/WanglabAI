<script lang="ts">
	import { getContext, onMount } from 'svelte';
	import { toast } from 'svelte-sonner';
	import { WEBUI_API_BASE_URL } from '$lib/constants';
	import ConnectionCard from './ConnectionCard.svelte';
	import SensitiveInput from '$lib/components/common/SensitiveInput.svelte';
	import Switch from '$lib/components/common/Switch.svelte';
	import IconButton from '$lib/components/common/IconButton.svelte';
	import Spinner from '$lib/components/common/Spinner.svelte';
	import Pencil from '$lib/components/icons/Pencil.svelte';
	import Database from '$lib/components/icons/Database.svelte';
	const i18n = getContext('i18n');
	const inputClass = 'w-full min-w-0 rounded-lg border border-gray-200 bg-transparent px-2.5 py-2 text-sm text-gray-900 outline-hidden focus:border-gray-400 dark:border-gray-700 dark:text-gray-100 dark:focus:border-gray-500';
	const fieldClass = 'flex min-w-0 flex-col gap-1.5 text-xs text-gray-500 dark:text-gray-400';
	let saved = { enabled: false, name: 'DataPro Search', tool_name: 'dataPro_search', url: 'https://datapro.hqd.cn-beijing.volces.com/mcp', key: '', key_saved: false, price: 0.075 };
	let draft = { ...saved };
	let editing = false;
	let loading = true;
	let saving = false;
	let error = '';
	async function config(body?: typeof draft) {
		const response = await fetch(`${WEBUI_API_BASE_URL}/configs/tools/professional-search`, {
			method: body ? 'POST' : 'GET', headers: { Authorization: `Bearer ${localStorage.token}`, 'Content-Type': 'application/json' },
			...(body ? { body: JSON.stringify(body) } : {})
		});
		const value = await response.json();
		if (!response.ok) throw new Error(typeof value.detail === 'string' ? value.detail : $i18n.t('Failed to save configuration'));
		return value;
	}
	onMount(async () => {
		try { saved = await config(); draft = { ...saved, price: Number(saved.price) }; }
		catch (reason) { error = String(reason); }
		finally { loading = false; }
	});
	function edit() { draft = { ...saved, price: Number(saved.price) }; editing = true; error = ''; }
	async function save() {
		if (saving) return;
		saving = true;
		try { saved = await config(draft); editing = false; toast.success($i18n.t('Connections settings updated')); }
		catch (reason) { error = String(reason); toast.error(error); }
		finally { saving = false; }
	}
</script>

<ConnectionCard>
	<div class="flex min-w-0 items-center gap-2">
		<button type="button" class="min-w-0 flex-1 text-start" aria-expanded={editing} disabled={loading || saving}
			on:click={() => { if (editing) editing = false; else edit(); }}>
			<div class="flex min-w-0 items-center gap-2">
				<Database className="size-4 text-gray-500" />
				<span class="truncate text-sm font-medium">Professional Search</span>
				<span class="size-2 shrink-0 rounded-full" class:bg-emerald-500={saved.enabled} class:bg-gray-400={!saved.enabled}></span>
			</div>
		</button>
		{#if loading}<Spinner className="size-4" />{:else if !editing}
			<IconButton label={$i18n.t('Edit Connection')} on:click={edit}><Pencil className="size-4" /></IconButton>
		{/if}
	</div>
	{#if editing}
		<form class="mt-3 border-t border-gray-100 pt-3 dark:border-gray-800" on:submit|preventDefault={save}>
			<fieldset disabled={saving} class="min-w-0 space-y-3">
				<label class={fieldClass}><span>{$i18n.t('URL')}</span><input type="url" class={inputClass} bind:value={draft.url} required /></label>
				<div class={fieldClass}><span>{$i18n.t('API Key')}</span>
					<SensitiveInput id="professional-search-key" bind:value={draft.key} required={!saved.key_saved && draft.enabled}
						placeholder={$i18n.t(saved.key_saved ? 'Saved; enter a new key to replace it' : 'API Key')}
						outerClassName={inputClass} inputClassName="w-full min-w-0 bg-transparent outline-hidden" />
				</div>
				<div class="grid grid-cols-2 items-end gap-3">
					<label class={fieldClass}><span>{$i18n.t('Price')} / {$i18n.t('per request')}</span><input type="number" min="0" max="100" step="0.000001" class={inputClass} bind:value={draft.price} required /></label>
					<div class="flex items-center justify-end gap-3 py-2 text-sm"><span id="professional-search-enabled">{$i18n.t('Enabled')}</span><Switch ariaLabelledbyId="professional-search-enabled" bind:state={draft.enabled} /></div>
				</div>
				{#if error}<div class="text-xs text-red-500" role="alert">{error}</div>{/if}
				<div class="flex justify-end gap-2 pt-1">
					<button type="button" class="rounded-lg px-3 py-2 text-sm hover:bg-gray-100 dark:hover:bg-gray-800" on:click={() => { editing = false; }}>{$i18n.t('Cancel')}</button>
					<button type="submit" class="flex items-center gap-2 rounded-lg bg-black px-3 py-2 text-sm text-white disabled:opacity-50 dark:bg-white dark:text-black">{#if saving}<Spinner className="size-4" />{/if}{$i18n.t('Apply')}</button>
				</div>
			</fieldset>
		</form>
	{:else if error}<div class="mt-2 text-xs text-red-500" role="alert">{error}</div>{/if}
</ConnectionCard>
