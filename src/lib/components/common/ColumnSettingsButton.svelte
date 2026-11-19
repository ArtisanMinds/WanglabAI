<script lang="ts">
	import { createEventDispatcher, getContext } from 'svelte';
	import type { Writable } from 'svelte/store';
	import type { i18n as I18n } from 'i18next';
	import Tooltip from './Tooltip.svelte';

	const i18n = getContext<Writable<I18n>>('i18n');
	const dispatch = createEventDispatcher();
</script>

<Tooltip content={$i18n.t('Column Settings')}>
	<button type="button"
		class="flex items-center space-x-1 rounded-xl p-2 text-sm font-medium transition hover:bg-gray-100 dark:bg-gray-900 dark:hover:bg-gray-850"
		aria-label={$i18n.t('Column Settings')} title={$i18n.t('Column Settings')}
		on:click={() => dispatch('open')}>
		<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 20 20" fill="currentColor" class="size-3.5" aria-hidden="true">
			<path d="M10 3.75a2 2 0 1 0-4 0 2 2 0 0 0 4 0ZM17.25 4.5a.75.75 0 0 0 0-1.5h-5.5a.75.75 0 0 0 0 1.5h5.5ZM5 3.75a.75.75 0 0 1-.75.75h-1.5a.75.75 0 0 1 0-1.5h1.5A.75.75 0 0 1 5 3.75ZM4.25 17a.75.75 0 0 0 0-1.5H2.75a.75.75 0 0 0 0 1.5h1.5ZM17.25 17a.75.75 0 0 0 0-1.5h-5.5a.75.75 0 0 0 0 1.5h5.5ZM9 10a.75.75 0 0 1-.75.75h-5.5a.75.75 0 0 1 0-1.5h5.5A.75.75 0 0 1 9 10ZM17.25 10.75a.75.75 0 0 0 0-1.5h-1.5a.75.75 0 0 0 0 1.5h1.5ZM14 10a2 2 0 1 0-4 0 2 2 0 0 0 4 0ZM10 16.25a2 2 0 1 0-4 0 2 2 0 0 0 4 0Z" />
		</svg>
	</button>
</Tooltip>
