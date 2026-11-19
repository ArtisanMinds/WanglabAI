<script lang="ts">
	import { getContext } from 'svelte';
	import type { Writable } from 'svelte/store';
	import type { i18n as I18n } from 'i18next';
	const i18n = getContext<Writable<I18n>>('i18n');
	export let day: string;
	export let count: number;
</script>
<h3 data-library-day={day} class="flex items-baseline gap-2 border-b border-gray-100 pb-2 pt-3 text-sm font-medium dark:border-gray-850">
	<time datetime={day}>{day}</time><span class="text-xs font-normal text-gray-500">{$i18n.t('{{count}} papers', {count})}</span>
</h3>
