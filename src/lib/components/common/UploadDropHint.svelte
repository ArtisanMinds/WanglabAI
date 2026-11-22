<script lang="ts">
	import { getContext } from 'svelte';
	import type { Writable } from 'svelte/store';
	import type { i18n as I18n } from 'i18next';
	import ArrowUpTray from '$lib/components/icons/ArrowUpTray.svelte';
	export let name: string;
	const i18n = getContext<Writable<I18n>>('i18n');
</script>

<div class="pointer-events-none absolute inset-2 z-20 rounded-lg border-2 border-dashed border-blue-400">
	<div class="absolute inset-x-3 bottom-3 flex items-center justify-center gap-2 rounded-lg bg-white/95 p-3 text-gray-700 shadow-sm dark:bg-gray-900/95 dark:text-gray-200" role="status">
		<ArrowUpTray className="size-4 shrink-0" /><span class="min-w-0 break-all">{$i18n.t('Drop to upload to {{name}}', { name })}</span>
	</div>
</div>
