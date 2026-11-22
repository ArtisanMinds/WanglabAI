<script context="module" lang="ts">
	import type { LibrarySettings } from '$lib/apis/library';

	type GuideModelCapabilities = { vision?: boolean; is_image_model?: boolean };
	type GuideCatalogModel = {
		id: string;
		name?: string;
		type?: string;
		isImageModel?: boolean;
		info?: { meta?: { capabilities?: GuideModelCapabilities } };
		meta?: { capabilities?: GuideModelCapabilities };
		capabilities?: GuideModelCapabilities;
	};
	type GuideModelOption = { value: string; label: string };

	/** AI guide reads page images, so only chat models that accept images are offered. */
	export function guideModelOptions(catalog: GuideCatalogModel[]): GuideModelOption[] {
		return catalog.filter((item) => {
			const capabilities = item.info?.meta?.capabilities ?? item.meta?.capabilities ?? item.capabilities;
			return !capabilities?.is_image_model && !item.isImageModel && capabilities?.vision !== false
				&& !['image', 'image_generation', 'tool'].includes(item.type ?? '')
				&& !['web_search', 'web_fetch', 'web_research'].includes(item.id);
		}).map((item) => ({ value: item.id, label: item.name || item.id }));
	}

	function supportedEffort(effort: string | null, levels: string[] | undefined) {
		return effort && levels?.includes(effort) ? effort : null;
	}

	export function reasoningEffortItems(reasoning: { levels: string[]; default?: string | null } | undefined, defaultLabel: string) {
		if (!reasoning?.levels?.length) return [];
		return [
			...(reasoning.default ? [] : [{ value: '', label: defaultLabel }]),
			...reasoning.levels.map(level => ({ value: level, label: level.charAt(0).toUpperCase() + level.slice(1) }))
		];
	}

	export function savedGuideReasoningEffort(settings: LibrarySettings, model: string) {
		if (model !== (settings.translation_model_id ?? settings.default_guide_model_id)) return null;
		return supportedEffort(settings.guide_reasoning_effort ?? null, settings.guide_reasoning_options?.[model]?.levels);
	}
</script>

<script lang="ts">
	import { getContext } from 'svelte';
	import type { Writable } from 'svelte/store';
	import type { i18n as I18n } from 'i18next';
	import type { LibraryGuideReasoningOptions } from '$lib/apis/library';
	import Selector from '$lib/components/common/Selector.svelte';
	import Tooltip from '$lib/components/common/Tooltip.svelte';
	import Info from '$lib/components/icons/InfoCircle.svelte';

	const i18n = getContext<Writable<I18n>>('i18n');
	const triggerStyle = 'min-h-10 disabled:cursor-default disabled:opacity-50';

	export let models: GuideModelOption[] = [];
	export let model = '';
	export let reasoningEffort: string | null = null;
	export let reasoningOptions: LibraryGuideReasoningOptions | undefined = undefined;
	export let showModelHelp = false;
	export let modelLabel = 'AI guide model';
	export let disabled = false;

	$: reasoning = reasoningOptions?.[model];
	$: levels = reasoning?.levels ?? [];
	$: defaultEffort = reasoning?.default ?? null;
	$: effortItems = reasoningEffortItems(reasoning, $i18n.t('Model default'));

	function selectModel(id: string) {
		model = id;
		reasoningEffort = supportedEffort(reasoningEffort, reasoningOptions?.[id]?.levels);
	}
</script>

<div class="grid grid-cols-[minmax(0,1fr)_min(8.5rem,43%)] items-start gap-3">
	<div class="min-w-0 space-y-2">
		<div class="flex items-center gap-1">
			<span>{$i18n.t(modelLabel)}</span>
			{#if showModelHelp}
				<Tooltip content={$i18n.t('Reads page images, translates them and writes the paper information, summary and guide. Only models that accept images are listed.')}>
					<Info className="size-3.5 text-gray-400" />
				</Tooltip>
			{/if}
		</div>
		<fieldset disabled={disabled || !models.length} class="min-w-0">
			<Selector
				value={model}
				items={models}
				ariaLabel={$i18n.t(modelLabel)}
				placeholder={$i18n.t(models.length ? 'Select a model' : 'No models available')}
				triggerClassName={triggerStyle}
				onSelect={selectModel}
			/>
		</fieldset>
	</div>
	<div class="min-w-0 space-y-2">
		<div>{$i18n.t('Thinking level')}</div>
		<fieldset disabled={disabled || !levels.length} class="min-w-0">
			<Selector
				value={reasoningEffort ?? defaultEffort ?? ''}
				items={effortItems}
				ariaLabel={$i18n.t('Thinking level')}
				placeholder={$i18n.t('Not supported')}
				searchEnabled={false}
				triggerClassName={`${triggerStyle} px-2! py-1! [&_[data-select-value]]:whitespace-normal [&_[data-select-value]]:text-xs [&_[data-select-value]]:leading-tight [&_[data-select-value]]:[overflow-wrap:anywhere]`}
				onSelect={(value) => reasoningEffort = value && value !== defaultEffort ? value : null}
			/>
		</fieldset>
	</div>
</div>
