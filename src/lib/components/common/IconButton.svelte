<script lang="ts">
	import Tooltip from './Tooltip.svelte';

	export let label: string;
	export let disabled = false;
	export let className = '';
</script>

<Tooltip content={label} allowHTML={false}>
	<button
		type="button"
		aria-label={label}
		{disabled}
		{...$$restProps}
		class="inline-flex size-8 shrink-0 items-center justify-center rounded-md text-gray-500 hover:bg-gray-100 hover:text-gray-900 focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-gray-400 disabled:pointer-events-none disabled:opacity-40 dark:text-gray-400 dark:hover:bg-gray-800 dark:hover:text-gray-100 {className}"
		on:click
		on:keydown
		on:mouseenter
		on:focus
	>
		<slot />
	</button>
</Tooltip>
