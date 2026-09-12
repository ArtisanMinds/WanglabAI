<script lang="ts">
	import { getContext } from 'svelte';
	import type { TaskConfig } from '$lib/apis/tasks';
	import Switch from '$lib/components/common/Switch.svelte';

	const i18n = getContext('i18n');
	export let config: TaskConfig;
	export let models = [];

	$: textModels = models.filter(
		(model) =>
			(model.is_active ?? model.info?.is_active ?? true) &&
			(model.meta ?? model.info?.meta)?.capabilities?.is_image_model !== true
	);
</script>

<div class="space-y-3 py-1 text-sm">
	<div class="flex items-center justify-between gap-3">
		<span id="title-generation-label" class="font-medium">{$i18n.t('Title Generation')}</span>
		<Switch
			bind:state={config.ENABLE_TITLE_GENERATION}
			ariaLabelledbyId="title-generation-label"
		/>
	</div>
	{#if config.ENABLE_TITLE_GENERATION}
		<label class="flex min-w-0 flex-col gap-1.5">
			<span class="text-xs text-gray-500 dark:text-gray-400">{$i18n.t('Title Generation Model')}</span>
			<select
				class="w-full min-w-0 rounded-lg border border-gray-200 bg-transparent py-2 ps-2.5 pe-8 text-sm outline-hidden dark:border-gray-700"
				bind:value={config.TASK_MODEL}
			>
				<option value="" class="bg-white dark:bg-gray-850">{$i18n.t('Current Model')}</option>
				{#each textModels as model (model.id)}
					<option value={model.id} class="bg-white dark:bg-gray-850">{model.name ?? model.id}</option>
				{/each}
			</select>
		</label>
	{/if}
</div>
