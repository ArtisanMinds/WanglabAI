<script lang="ts">
	import { FORK_ARROW_PATHS, FORK_ARROW_TRANSFORM } from '../../../../wangh/dsh/packages/client/ui-primitives/src/client/icons/fork-arrow-artwork';
	export let className = 'w-4 h-4';
	export let strokeWidth = '1.8';
</script>

<svg
	aria-hidden="true"
	xmlns="http://www.w3.org/2000/svg"
	fill="none"
	viewBox="0 0 24 24"
	stroke-width={strokeWidth}
	stroke="currentColor"
	class={className}
>
	<g transform={FORK_ARROW_TRANSFORM} stroke-linecap="round" stroke-linejoin="round">
		{#each FORK_ARROW_PATHS as path}
			<path d={path} />
		{/each}
	</g>
</svg>
