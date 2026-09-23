<script lang="ts">
	import { getContext } from 'svelte';
	import type { TaskConfig } from '$lib/apis/tasks';
	import SettingLabel from '$lib/components/common/SettingLabel.svelte';
	import SettingRow from '$lib/components/common/SettingRow.svelte';
	import Switch from '$lib/components/common/Switch.svelte';
	import ModelSelector from './ModelSelector.svelte';

	const i18n = getContext('i18n');
	export let config: TaskConfig;
	export let models = [];

	$: textModels = models.filter(
		(model) =>
			(model.is_active ?? model.info?.is_active ?? true) &&
			(model.meta ?? model.info?.meta)?.capabilities?.is_image_model !== true
	);
	$: titleModelIds = config.TASK_MODEL ? [config.TASK_MODEL] : [];
</script>

<section class="py-2">
	<SettingRow>
		<SettingLabel id="title-generation-label" label={$i18n.t('Title Generation')} />
		<Switch bind:state={config.ENABLE_TITLE_GENERATION} ariaLabelledbyId="title-generation-label" />
	</SettingRow>
	{#if config.ENABLE_TITLE_GENERATION}
		<ModelSelector
			title={$i18n.t('Title Generation Model')}
			models={textModels}
			modelIds={titleModelIds}
			multiple={false}
			emptyOptionLabel={$i18n.t('Current Model')}
			onChange={(ids) => (config.TASK_MODEL = ids[0] ?? '')}
		/>
	{/if}
</section>
