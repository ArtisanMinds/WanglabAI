<script lang="ts">
	import type { Writable } from 'svelte/store';
	import type { i18n as I18n } from 'i18next';
	import { getContext, onMount, tick } from 'svelte';
	import { getModels } from '$lib/apis';
	import { getLibrarySettings, saveLibrarySettings, type LibrarySettings } from '$lib/apis/library';
	import { config, settings as chatSettings } from '$lib/stores';
	import Selector from '$lib/components/common/Selector.svelte';
	import Tooltip from '$lib/components/common/Tooltip.svelte';
	import Spinner from '$lib/components/common/Spinner.svelte';
	import { Info } from 'lucide-svelte';
	import { toast } from 'svelte-sonner';
	const i18n = getContext<Writable<I18n>>('i18n');

	export let value: LibrarySettings | null = null;
	export let embedded = false;
	export let purpose: 'settings' | 'translation' | 'recognition' | 'research' = 'settings';
	export let disabled = false;
	export let onStart: (entireDocument: boolean) => Promise<void> = async () => {};
	let models: { value: string; label: string }[] = [];
	let recognitionModels: typeof models = [];
	let glossary = '';
	let saving = false;
	let loading = true;
	let translationModel = '';
	let indexModel = '';
	let recognitionModel = '';
	let language = 'zh-CN';
	onMount(async () => {
		try {
			const [settings, catalog] = await Promise.all([value ? Promise.resolve(value) : getLibrarySettings(localStorage.token), getModels(localStorage.token)]);
			const textModels = catalog.filter((model) => !(model.info?.meta?.capabilities ?? model.meta?.capabilities ?? model.capabilities)?.is_image_model && !model.isImageModel && !['image', 'image_generation', 'tool'].includes(model.type) && !['web_search', 'web_fetch', 'web_research'].includes(model.id));
			models = textModels.map((model) => ({ value: model.id, label: model.name || model.id }));
			recognitionModels = textModels.filter((model) => (model.info?.meta?.capabilities ?? model.meta?.capabilities ?? model.capabilities)?.vision !== false).map((model) => ({ value: model.id, label: model.name || model.id }));
			const preferred = [$chatSettings?.models?.[0], ...($config?.default_models?.split(',') ?? [])].find((id) => models.some((model) => model.value === id)) ?? models[0]?.value ?? '';
			value = settings; translationModel = settings.translation_model_id || preferred; indexModel = settings.index_model_id || preferred;
			recognitionModel = settings.recognition_model_id || recognitionModels.find((model) => model.value === preferred)?.value || recognitionModels[0]?.value || '';
			language = settings.target_language;
			glossary = Object.entries(settings.glossary).map(([source, target]) => `${source}\t${target}`).join('\n');
		} catch (reason) { toast.error(String(reason)); }
		finally { loading = false; }
	});
	async function save(entireDocument = false) {
		saving = true;
		try {
			const patch: Partial<LibrarySettings> = {};
			if (purpose === 'settings' || purpose === 'translation') {
				const terms: Record<string, string> = {};
				for (const line of glossary.split('\n').filter((line) => line.trim())) {
					const parts = line.split('\t');
					if (parts.length !== 2 || !parts.every((part) => part.trim())) throw new Error($i18n.t('Use one term and translation per line, separated by a tab'));
					terms[parts[0].trim()] = parts[1].trim();
				}
				Object.assign(patch, { translation_model_id: translationModel || null, target_language: language, glossary: terms });
			}
			if (purpose === 'settings' || purpose === 'research') patch.index_model_id = indexModel || null;
			if (purpose === 'settings' || purpose === 'recognition') patch.recognition_model_id = recognitionModel || null;
			value = await saveLibrarySettings(localStorage.token, patch);
			if (purpose === 'settings') toast.success($i18n.t('Saved'));
			else { await tick(); await onStart(entireDocument); }
		} catch (reason) { toast.error(reason instanceof Error ? reason.message : String(reason)); }
		finally { saving = false; }
	}
</script>

<div class="space-y-4 text-sm" class:p-4={!embedded}>
	{#if purpose === 'settings'}<div class="flex items-center justify-between"><span class="font-medium">{$i18n.t('Models and translation')}</span><Tooltip content={$i18n.t('PDF parsing is local. Recognition, translation and research use your credits.')}><Info size={15} class="text-gray-400" /></Tooltip></div>{/if}
	{#if purpose === 'settings' || purpose === 'translation'}
		<div class="space-y-2"><span>{$i18n.t('Translation model')}</span><Selector bind:value={translationModel} items={models} ariaLabel={$i18n.t('Translation model')} /></div>
		<div class="space-y-2"><span>{$i18n.t('Target language')}</span><Selector bind:value={language} searchEnabled={false} items={[{value:'zh-CN',label:'简体中文'},{value:'en',label:'English'}]} ariaLabel={$i18n.t('Target language')} /></div>
	{/if}
	{#if purpose === 'settings' || purpose === 'recognition'}<div class="space-y-2"><span>{$i18n.t('Recognition model')}</span><Selector bind:value={recognitionModel} items={recognitionModels} ariaLabel={$i18n.t('Recognition model')} /></div>{/if}
	{#if purpose === 'settings' || purpose === 'research'}<div class="space-y-2"><span>{$i18n.t('Research model')}</span><Selector bind:value={indexModel} items={models} ariaLabel={$i18n.t('Research model')} /></div>{/if}
	{#if purpose === 'settings' || purpose === 'translation'}<details open={purpose === 'settings'} class="space-y-2"><summary class="cursor-pointer text-xs text-gray-500">{$i18n.t('Glossary')}</summary><textarea id="library-glossary" class="min-h-24 w-full resize-y rounded-xl bg-gray-50 p-3 text-xs outline-none dark:bg-gray-850" bind:value={glossary} aria-label={$i18n.t('Glossary')} placeholder={$i18n.t('Term → translation (paste two columns)')}></textarea></details>{/if}
	<div class="flex flex-wrap items-center gap-2">
		<button disabled={disabled || saving || loading} class="flex items-center justify-center gap-2 rounded-xl bg-gray-900 px-4 py-2 text-white disabled:opacity-50 dark:bg-white dark:text-gray-900" on:click={() => save()}>{#if saving || loading}<Spinner className="size-3.5" />{/if}{$i18n.t(purpose === 'translation' ? 'Translate this page' : purpose === 'recognition' ? 'Recognize this page' : purpose === 'research' ? 'Start research' : 'Save')}</button>
		{#if purpose === 'translation' || purpose === 'recognition'}<button disabled={disabled || saving || loading} class="rounded-xl px-3 py-2 text-gray-500 hover:bg-gray-100 disabled:opacity-50 dark:hover:bg-gray-850" on:click={() => save(true)}>{$i18n.t(purpose === 'translation' ? 'Translate entire document' : 'Recognize document')}</button>{/if}
	</div>
</div>

<style>
	button { transition: background-color .15s, filter .15s, opacity .15s; }
	button:hover:not(:disabled) { filter: brightness(.9); }
	button:active:not(:disabled) { filter: brightness(.82); }
	button:focus-visible { outline: 2px solid #6b7280; outline-offset: 2px; }
</style>
