<script lang="ts">
	import { fade } from 'svelte/transition';

	export let token;
	export let done = true;

	$: raw = token?.raw ?? '';
	$: texts = raw.split(' ');
</script>

{#if done}
	{raw}
{:else}
	{#each texts as text}
		<span class="" transition:fade={{ duration: 100 }}>
			{text}{' '}
		</span>
	{/each}
{/if}
