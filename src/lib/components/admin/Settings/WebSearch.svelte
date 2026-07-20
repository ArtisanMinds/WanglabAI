<script lang="ts">
	import { getContext, onMount } from 'svelte';
	import { getRAGConfig, updateRAGConfig } from '$lib/apis/retrieval';
	import Switch from '$lib/components/common/Switch.svelte';

	const i18n = getContext('i18n');
	export let saveHandler: Function;
	let webConfig: any = null;

	const submitHandler = async () => {
		const result = await updateRAGConfig(localStorage.token, { web: webConfig });
		webConfig = result.web;
		saveHandler();
	};

	onMount(async () => {
		const result = await getRAGConfig(localStorage.token);
		webConfig = result?.web ?? null;
	});
</script>

<form
	class="flex flex-col h-full justify-between space-y-3 text-sm"
	on:submit|preventDefault={submitHandler}
>
	{#if webConfig}
		<div class="overflow-y-scroll scrollbar-hidden h-full">
			<section class="space-y-3">
				<div class="text-base font-medium">{$i18n.t('Native Web Search')}</div>
				<div class="text-xs text-gray-500 dark:text-gray-400">
					{$i18n.t('Web search is provided directly by Responses, Claude and Gemini models.')}
				</div>
				<div class="flex items-center justify-between">
					<span class="text-xs font-medium">{$i18n.t('Web Search')}</span>
					<Switch bind:state={webConfig.ENABLE_WEB_SEARCH} />
				</div>
			</section>
		</div>

		<div class="pt-3 flex justify-end">
			<button
				class="px-4 py-2 text-sm bg-gray-900 text-white dark:bg-white dark:text-black rounded-full"
				type="submit"
			>
				{$i18n.t('Save')}
			</button>
		</div>
	{/if}
</form>
