<script lang="ts">
	import { getContext } from 'svelte';
	import MenuLines from '$lib/components/icons/MenuLines.svelte';
	import Tooltip from './Tooltip.svelte';

	const i18n = getContext('i18n');
	export let name = '';
	export let index = 0;
	export let count = 0;
	export let scope = '';
	export let onMove: (from: number, to: number) => void;
	$: label = $i18n.t('Reorder {{name}}', { name });
</script>

<Tooltip content={label}>
	<button
		type="button"
		data-reorder-handle={scope}
		class="size-7 shrink-0 cursor-grab touch-none rounded-md text-gray-400 transition-colors hover:text-gray-800 focus-visible:text-gray-800 active:cursor-grabbing dark:text-gray-500 dark:hover:text-gray-200 dark:focus-visible:text-gray-200"
		aria-label={label}
		on:keydown={(event) => {
			if (event.key !== 'ArrowUp' && event.key !== 'ArrowDown') return;
			event.preventDefault();
			const next = index + (event.key === 'ArrowUp' ? -1 : 1);
			if (next >= 0 && next < count) onMove(index, next);
		}}
	>
		<MenuLines className="mx-auto size-4" />
	</button>
</Tooltip>
