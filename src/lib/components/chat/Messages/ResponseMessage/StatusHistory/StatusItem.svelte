<script>
	import { formatTokenCount } from '$lib/utils/tokenEstimation';
	import { getContext } from 'svelte';
	const i18n = getContext('i18n');
	import WebSearchResults from '../WebSearchResults.svelte';

	export let status = null;
	export let done = false;
</script>

{#if !status?.hidden}
	<div class="status-description flex items-center gap-2 py-0.5 w-full text-left">
		{#if status?.action === 'web_search' && (status?.urls || status?.items)}
			<WebSearchResults {status}>
				<div class="flex flex-col justify-center -space-y-0.5">
					<div
						class="{(done || status?.done) === false
							? 'shimmer'
							: ''} text-base line-clamp-1 text-wrap"
					>
						<!-- $i18n.t('Searched {{count}} sites') -->
						{#if status?.description?.includes('{{count}}')}
							{$i18n.t(status?.description, {
								count: (status?.urls || status?.items).length
							})}
						{:else}
							{$i18n.t(status?.description ?? '')}
						{/if}
					</div>
				</div>
			</WebSearchResults>
		{:else if status?.action === 'source_truncated' && status?.sources}
			<div class="flex flex-col justify-center -space-y-0.5">
				<div class="text-gray-500 dark:text-gray-500 text-base line-clamp-1 text-wrap">
					{$i18n.t('File content truncated to fit context budget')}
				</div>
				<div class="text-gray-400 dark:text-gray-600 text-xs mt-1">
					{#each status.sources as src}
						<span class="mr-2">
							{#if src.status === 'dropped'}
								「{src.name}」{$i18n.t('dropped')}
							{:else}
								「{src.name}」{formatTokenCount(src.kept_tokens)}/{formatTokenCount(src.original_tokens)} {$i18n.t('tokens')}
							{/if}
						</span>
					{/each}
				</div>
			</div>
		{:else if status?.action === 'context_truncated'}
			<div class="flex flex-col justify-center -space-y-0.5">
				<div class="text-gray-500 dark:text-gray-500 text-base line-clamp-1 text-wrap">
					{$i18n.t('Conversation history trimmed to fit {{maxContext}} token limit', {
						maxContext: status?.max_context ?? ''
					})}
				</div>
			</div>
		{:else if status?.action === 'sources_retrieved' && status?.count !== undefined}
			<div class="flex flex-col justify-center -space-y-0.5">
				<div
					class="{(done || status?.done) === false
						? 'shimmer'
						: ''} text-gray-500 dark:text-gray-500 text-base line-clamp-1 text-wrap"
				>
					{#if status.count === 0}
						{$i18n.t('No sources found')}
					{:else if status.count === 1}
						{$i18n.t('Retrieved 1 source')}
					{:else}
						<!-- {$i18n.t('Source')} -->
						<!-- {$i18n.t('No source available')} -->
						<!-- {$i18n.t('No distance available')} -->
						<!-- {$i18n.t('Retrieved {{count}} sources')} -->
						{$i18n.t('Retrieved {{count}} sources', {
							count: status.count
						})}
					{/if}
				</div>
			</div>
		{:else}
			<div class="flex flex-col justify-center -space-y-0.5">
				<div
					class="{(done || status?.done) === false
						? 'shimmer'
						: ''} text-gray-500 dark:text-gray-500 text-base line-clamp-1 text-wrap"
				>
					<!-- $i18n.t(`Searching "{{searchQuery}}"`) -->
					{#if status?.description?.includes('{{searchQuery}}')}
						{$i18n.t(status?.description, {
							searchQuery: status?.query
						})}
					{:else}
						{$i18n.t(status?.description ?? '')}
					{/if}
				</div>
			</div>
		{/if}
	</div>
{/if}
