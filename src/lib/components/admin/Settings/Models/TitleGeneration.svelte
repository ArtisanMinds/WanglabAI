<script lang="ts">
	import { getContext } from 'svelte';
	import type { TaskConfig } from '$lib/apis/tasks';
	import SettingLabel from '$lib/components/common/SettingLabel.svelte';
	import SettingRow from '$lib/components/common/SettingRow.svelte';
	import Switch from '$lib/components/common/Switch.svelte';

	const i18n = getContext('i18n');
	export let config: TaskConfig;
</script>

<section class="py-2">
	<SettingRow>
		<SettingLabel id="title-generation-label" label={$i18n.t('Title Generation')} />
		<Switch bind:state={config.ENABLE_TITLE_GENERATION} ariaLabelledbyId="title-generation-label" />
	</SettingRow>
	{#if config.ENABLE_TITLE_GENERATION}
		<SettingRow>
			<SettingLabel label={$i18n.t('Title Generation Model')} />
			<span class="min-w-0 break-all text-gray-500 dark:text-gray-400">{config.TITLE_GENERATION_MODEL}</span>
		</SettingRow>
	{/if}
</section>
