<script lang="ts">
	import { getContext } from 'svelte';
	import type { MemoryConfig } from '$lib/apis/memories';
	import SettingLabel from '$lib/components/common/SettingLabel.svelte';
	import SettingRow from '$lib/components/common/SettingRow.svelte';
	import Switch from '$lib/components/common/Switch.svelte';
	import ModelSelector from './ModelSelector.svelte';

	const i18n = getContext('i18n');
	export let config: MemoryConfig;
	export let models = [];

	$: textModels = models.filter(
		(model) =>
			(model.is_active ?? model.info?.is_active ?? true) &&
			(model.meta ?? model.info?.meta)?.capabilities?.is_image_model !== true
	);
	$: memoryModelIds = config.USER_MEMORY_MODEL ? [config.USER_MEMORY_MODEL] : [];
</script>

<section class="py-2">
	<SettingRow>
		<SettingLabel
			id="user-memory-admin-label"
			label={$i18n.t('User memory')}
			description={$i18n.t(
				'Lets each user turn on memory in Settings > Personalization. Off by default for every user.'
			)}
		/>
		<Switch bind:state={config.ENABLE_USER_MEMORY} ariaLabelledbyId="user-memory-admin-label" />
	</SettingRow>
	{#if config.ENABLE_USER_MEMORY}
		<ModelSelector
			title={$i18n.t('Memory extraction model')}
			tooltip={$i18n.t('One call per finished reply, billed to that user. Choose a low-cost text model.')}
			models={textModels}
			modelIds={memoryModelIds}
			multiple={false}
			emptyOptionLabel={$i18n.t('Title Generation Model')}
			onChange={(ids) => (config.USER_MEMORY_MODEL = ids[0] ?? '')}
		/>
	{/if}
</section>
