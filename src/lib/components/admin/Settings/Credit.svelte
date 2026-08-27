<script lang="ts">
	import { onMount, getContext } from 'svelte';
	import { getUsageConfig, setUsageConfig } from '$lib/apis/configs';

	const i18n = getContext('i18n');

	export let saveHandler: Function;

	let config = null;

	const submitHandler = async () => {
		await setUsageConfig(localStorage.token, config);
	};

	onMount(async () => {
		const res = await getUsageConfig(localStorage.token);
		if (res) {
			config = res;
		}
	});
</script>

<form
	class="flex flex-col h-full justify-between space-y-3 text-sm"
	on:submit|preventDefault={async () => {
		await submitHandler();
		saveHandler();
	}}
>
	<div class="space-y-3 overflow-y-scroll scrollbar-hidden h-full">
		{#if config}
			<div>
				<div class="mb-3">
					<div class="mb-2.5 text-base font-medium">{$i18n.t('Credit')}</div>
					<hr class="border-gray-100 dark:border-gray-850 my-2" />

					<div class="flex mt-2 w-full justify-between">
						<div class="self-center text-xs font-medium">{$i18n.t('Default Credit for User')}</div>
					</div>
					<div class="flex mt-2 space-x-2">
						<input
							class="w-full rounded-lg py-2 px-4 text-sm bg-gray-50 dark:text-gray-300 dark:bg-gray-850 outline-hidden"
							bind:value={config.CREDIT_DEFAULT_CREDIT}
							type="number"
							step="0.0001"
							required
						/>
					</div>
				</div>
			</div>
		{/if}
	</div>

	<div class="flex justify-end pt-3 text-sm font-medium">
		<button
			class="px-3.5 py-1.5 text-sm font-medium bg-black hover:bg-gray-900 text-white dark:bg-white dark:text-black dark:hover:bg-gray-100 transition rounded-full"
			type="submit"
		>
			{$i18n.t('Save')}
		</button>
	</div>
</form>
