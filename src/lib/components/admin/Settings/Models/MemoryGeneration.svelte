<script lang="ts">
	import { getContext } from 'svelte';
	import type { MemoryConfig } from '$lib/apis/memories';
	import SettingLabel from '$lib/components/common/SettingLabel.svelte';
	import SettingRow from '$lib/components/common/SettingRow.svelte';
	import Switch from '$lib/components/common/Switch.svelte';

	const i18n = getContext('i18n');
	export let config: MemoryConfig;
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
		<SettingRow>
			<SettingLabel label={$i18n.t('Memory extraction model')} />
			<span class="min-w-0 break-all text-gray-500 dark:text-gray-400">{config.USER_MEMORY_MODEL}</span>
		</SettingRow>
	{/if}
</section>
