<script lang="ts">
	import { getContext } from 'svelte';
	const i18n = getContext('i18n');

	import XMark from '$lib/components/icons/XMark.svelte';
	import IconButton from '$lib/components/common/IconButton.svelte';
	import Selector from '$lib/components/common/Selector.svelte';
	import SettingLabel from '$lib/components/common/SettingLabel.svelte';
	import SettingRow from '$lib/components/common/SettingRow.svelte';

	export let title = '';
	export let tooltip = '';
	export let models = [];
	export let modelIds = [];
	export let multiple = true;
	export let emptyOptionLabel = '';
	export let onChange: (modelIds: string[]) => void = () => {};

	let selectedModelId = '';

	$: selectorItems = [
		...(emptyOptionLabel ? [{ value: '', label: emptyOptionLabel }] : []),
		...models
			.filter((model) => !multiple || !modelIds.includes(model.id))
			.map((model) => ({ value: model.id, label: model.name || model.id }))
	];
	$: if (!multiple && selectedModelId !== (modelIds[0] ?? '')) {
		selectedModelId = modelIds[0] ?? '';
	}

	const selectModel = (modelId: string) => {
		if (multiple) {
			if (!modelId) return;
			if (!modelIds.includes(modelId)) modelIds = [...modelIds, modelId];
			selectedModelId = '';
		} else {
			modelIds = modelId ? [modelId] : [];
		}
		onChange(modelIds);
	};

	const removeModel = (modelIdx: number) => {
		modelIds = modelIds.filter((_, idx) => idx !== modelIdx);
		onChange(modelIds);
	};
</script>

<SettingRow align={multiple && modelIds.length > 0 ? 'start' : 'center'} className="py-3">
	<div class="min-w-0 pt-0.5 font-medium sm:max-w-[16rem]">
		<SettingLabel label={title} description={tooltip || undefined} />
	</div>

	<div class="w-full min-w-0 sm:w-[min(32rem,65%)]">
		<Selector
			items={selectorItems}
			placeholder={emptyOptionLabel || $i18n.t('Select a model')}
			searchPlaceholder={$i18n.t('Search a model')}
			bind:value={selectedModelId}
			onSelect={selectModel}
		/>

		{#if multiple && modelIds.length > 0}
			<div class="mt-1.5 divide-y divide-gray-100 px-1 dark:divide-gray-800">
				{#each modelIds as modelId, modelIdx}
					<div class="flex min-h-9 w-full items-center justify-between gap-2 px-2 text-sm">
						<div class="min-w-0 flex-1 truncate">
							{models.find((model) => model.id === modelId)?.name ?? modelId}
						</div>
						<IconButton
							className="!size-7"
							label={$i18n.t('Remove Model')}
							on:click={() => removeModel(modelIdx)}
						>
							<XMark className="size-3.5" />
						</IconButton>
					</div>
				{/each}
			</div>
		{:else if multiple}
			<div class="px-2 pt-2 text-xs text-gray-500">
				{$i18n.t('No models selected')}
			</div>
		{/if}
	</div>
</SettingRow>
