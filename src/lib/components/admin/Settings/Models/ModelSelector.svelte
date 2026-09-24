<script lang="ts">
	import { getContext } from 'svelte';
	const i18n = getContext('i18n');

	import XMark from '$lib/components/icons/XMark.svelte';
	import IconButton from '$lib/components/common/IconButton.svelte';
	import Selector from '$lib/components/common/Selector.svelte';
	import SettingLabel from '$lib/components/common/SettingLabel.svelte';
	import SettingRow from '$lib/components/common/SettingRow.svelte';
	import ReorderHandle from '$lib/components/common/ReorderHandle.svelte';
	import { sortableList } from '$lib/actions/sortable';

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

	const moveModel = (from: number, to: number) => {
		const reordered = [...modelIds];
		const [id] = reordered.splice(from, 1);
		reordered.splice(to, 0, id);
		modelIds = reordered;
		onChange(modelIds);
	};
</script>

<SettingRow align={multiple && modelIds.length > 0 ? 'start' : 'center'} className="py-3">
	<div class="min-w-0 pt-0.5 font-medium sm:max-w-[16rem]">
		<SettingLabel label={title} description={tooltip || undefined} />
	</div>

	<div class="w-full min-w-0 sm:w-[min(32rem,65%)]">
		<Selector
			ariaLabel={title}
			items={selectorItems}
			placeholder={emptyOptionLabel || $i18n.t('Select a model')}
			searchPlaceholder={$i18n.t('Search a model')}
			bind:value={selectedModelId}
			onSelect={selectModel}
		/>

		{#if multiple && modelIds.length > 0}
			<div class="mt-1.5 space-y-0.5" use:sortableList={{ move: moveModel }}>
				{#each modelIds as modelId, modelIdx (modelId)}
					{@const modelName = models.find((model) => model.id === modelId)?.name ?? modelId}
					<div data-sort-item class="group flex min-h-10 min-w-0 items-center gap-1 rounded-lg px-1 py-1 text-sm hover:bg-gray-50 dark:hover:bg-gray-850">
						<ReorderHandle name={modelName} index={modelIdx} count={modelIds.length} onMove={moveModel} />
						<div class="min-w-0 flex-1 truncate">
							{modelName}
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
