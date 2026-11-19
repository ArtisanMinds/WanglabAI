<script lang="ts">
	import type { Writable } from 'svelte/store';
	import type { i18n as I18n } from 'i18next';
	import { getContext, onMount } from 'svelte';
	import { getModels } from '$lib/apis';
	import { getLibrarySettings, saveLibrarySettings, type LibrarySettings } from '$lib/apis/library';
	import { config, settings as chatSettings } from '$lib/stores';
	import Selector from '$lib/components/common/Selector.svelte';
	import Tooltip from '$lib/components/common/Tooltip.svelte';
	import Spinner from '$lib/components/common/Spinner.svelte';
	import Switch from '$lib/components/common/Switch.svelte';
	import Info from '$lib/components/icons/InfoCircle.svelte';
	import LibraryGlossaryEditor from './LibraryGlossaryEditor.svelte';
	import { toast } from 'svelte-sonner';
	const i18n = getContext<Writable<I18n>>('i18n');

	export let value: LibrarySettings | null = null;
	export let embedded = false;
	export let paperId: string | undefined = undefined;
	export let disabled = false;
	let models: { value: string; label: string }[] = [];
	let recognitionModels: typeof models = [];
	let glossary: Record<string, string> = {};
	let instructions = '';
	let personal = true;
	let saving = false;
	let loading = true;
	let translationModel = '';
	let initialModel = '';
	let language = 'zh-CN';
	// Group term tables left out of my translations; a new table applies until turned off.
	let tablesOff = new Set<string>();
	const tableKey = (groupId: string, tableId: string) => `${groupId}:${tableId}`;
	function toggleTable(key: string) {
		tablesOff.has(key) ? tablesOff.delete(key) : tablesOff.add(key);
		tablesOff = tablesOff;
	}
	onMount(async () => {
		try {
			const [settings, catalog] = await Promise.all([value ? Promise.resolve(value) : getLibrarySettings(localStorage.token, paperId), getModels(localStorage.token)]);
			const textModels = catalog.filter((model) => !(model.info?.meta?.capabilities ?? model.meta?.capabilities ?? model.capabilities)?.is_image_model && !model.isImageModel && !['image', 'image_generation', 'tool'].includes(model.type) && !['web_search', 'web_fetch', 'web_research'].includes(model.id));
			models = textModels.map((model) => ({ value: model.id, label: model.name || model.id }));
			recognitionModels = textModels.filter((model) => (model.info?.meta?.capabilities ?? model.meta?.capabilities ?? model.capabilities)?.vision !== false).map((model) => ({ value: model.id, label: model.name || model.id }));
			const preferred = [$chatSettings?.models?.[0], ...($config?.default_models?.split(',') ?? [])].find((id) => models.some((model) => model.value === id)) ?? models[0]?.value ?? '';
			value = settings;
			// AI guide reads page images, so only models that accept images are offered.
			initialModel = translationModel = [settings.translation_model_id, settings.default_guide_model_id, preferred]
				.find((id) => recognitionModels.some((model) => model.value === id)) ?? recognitionModels[0]?.value ?? '';
			language = settings.target_language;
			glossary = { ...settings.glossary }; instructions = settings.translation_instructions ?? '';
			tablesOff = new Set(settings.glossary_tables_off ?? []);
			personal = settings.personal_glossary ?? true;
		} catch (reason) { toast.error(String(reason)); }
		finally { loading = false; }
	});
	async function save() {
		saving = true;
		try {
			value = await saveLibrarySettings(localStorage.token, {
				...(translationModel !== initialModel ? { translation_model_id: translationModel || null } : {}),
				target_language: language,
				glossary, translation_instructions: instructions, glossary_tables_off: [...tablesOff], personal_glossary: personal
			}, paperId);
			initialModel = translationModel;
			toast.success($i18n.t('Saved'));
		} catch (reason) { toast.error(reason instanceof Error ? reason.message : String(reason)); }
		finally { saving = false; }
	}
</script>

<div class="space-y-4 text-sm" class:p-4={!embedded}>
		<div class="space-y-2"><span class="flex items-center gap-1">{$i18n.t('AI guide model')}<Tooltip content={$i18n.t('Reads page images, translates them and writes the paper information, summary and guide. Only models that accept images are listed.')}><Info className="size-3.5 text-gray-400" /></Tooltip></span><Selector bind:value={translationModel} items={recognitionModels} ariaLabel={$i18n.t('AI guide model')} /></div>
		<div class="space-y-2"><span>{$i18n.t('Target language')}</span><Selector bind:value={language} searchEnabled={false} items={[{value:'zh-CN',label:'简体中文'},{value:'en',label:'English'}]} ariaLabel={$i18n.t('Target language')} /></div>
	{#if !loading}
		<details open class="space-y-2"><summary class="cursor-pointer text-xs text-gray-500">{$i18n.t('My glossary')}{#if Object.keys(glossary).length} · {Object.keys(glossary).length}{/if}</summary>
			<div class="flex h-7 items-center justify-between gap-3 text-xs"><span>{$i18n.t('Use my glossary')}</span><Switch bind:state={personal} /></div>
			<LibraryGlossaryEditor bind:value={glossary} /></details>
		{#each value?.group_translation ?? [] as group (group.group_id)}
			{@const tables = group.tables ?? []}
			<details class="space-y-1.5"><summary class="cursor-pointer text-xs text-gray-500">{$i18n.t('Group terms: {{name}}', { name: group.name })} · {$i18n.t('{{used}} of {{count}} tables', { used: tables.filter((table) => !tablesOff.has(tableKey(group.group_id, table.id))).length, count: tables.length })}</summary>
				{#each tables as table (table.id)}
					{@const key = tableKey(group.group_id, table.id)}
					<details class="group/table rounded-xl bg-gray-50 dark:bg-gray-850">
						<summary class="flex h-9 cursor-pointer list-none items-center gap-2.5 px-3 text-xs">
							<input type="checkbox" class="size-3.5 accent-gray-900 dark:accent-white" checked={!tablesOff.has(key)} aria-label={$i18n.t('Use this term table')}
								on:click|stopPropagation on:change={() => toggleTable(key)} />
							<span class="min-w-0 flex-1 truncate {tablesOff.has(key) ? 'text-gray-400' : ''}" title={table.name || $i18n.t('Group glossary')}>{table.name || $i18n.t('Group glossary')}</span>
							<span class="tabular-nums text-gray-400">{Object.keys(table.terms).length}</span>
						</summary>
						<div class="space-y-2 px-3 pb-3">
							{#if table.instructions.trim()}<p class="whitespace-pre-wrap text-xs text-gray-600 dark:text-gray-300"><span class="text-gray-400">{$i18n.t('Requirements')}：</span>{table.instructions}</p>{/if}
							<LibraryGlossaryEditor value={table.terms} readonly />
						</div>
					</details>
				{/each}
				{#if tables.length > 1}<p class="text-[11px] text-gray-400">{$i18n.t('When two tables list the same term, the higher one wins.')}</p>{/if}
			</details>
		{/each}
		<details class="space-y-2"><summary class="cursor-pointer text-xs text-gray-500">{$i18n.t('Translation guidance')}{#if instructions.trim()} · {$i18n.t('Custom')}{/if}</summary>
			<textarea class="min-h-20 w-full resize-y rounded-xl bg-gray-50 p-3 text-xs outline-none dark:bg-gray-850" bind:value={instructions} maxlength="4000" aria-label={$i18n.t('Translation guidance')} placeholder={$i18n.t('For example: use concise academic language. Add fixed translations to your glossary.')}></textarea>
			<p class="text-xs text-gray-400">{$i18n.t('Personal terms take priority over group terms. Exact terms take priority over general translation guidance.')}</p>
		</details>
	{/if}
	<div class="flex flex-wrap items-center gap-2">
		<button disabled={disabled || saving || loading} class="flex items-center justify-center gap-2 rounded-xl bg-gray-900 px-4 py-2 text-white disabled:opacity-50 dark:bg-white dark:text-gray-900" on:click={() => save()}>{#if saving || loading}<Spinner className="size-3.5" />{/if}{$i18n.t('Save')}</button>
	</div>
</div>

<style>
	button { transition: background-color .15s, filter .15s, opacity .15s; }
	button:hover:not(:disabled) { filter: brightness(.9); }
	button:active:not(:disabled) { filter: brightness(.82); }
	button:focus-visible { outline: 2px solid #6b7280; outline-offset: 2px; }
</style>
