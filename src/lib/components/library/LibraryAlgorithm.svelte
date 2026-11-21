<script lang="ts">
	import KatexRenderer from '$lib/components/chat/Messages/Markdown/KatexRenderer.svelte';
	import { algorithmRows } from '$lib/utils/libraryAlgorithm';
	export let text: string;
	export let showNumberInTitle = false;
</script>

<div class="algorithm-sheet">
	{#each algorithmRows(text) as row}
		<div class="algorithm-row" class:heading={row.heading}>
			{#if row.number}<span class="step">{row.number}</span>{/if}
			<div class:wide={!row.number} style:padding-inline-start={row.indent + 'ch'}>{#if row.heading && showNumberInTitle}{text.match(/(?:Algorithm\b|算法)\s*[A-Z]?\d+/i)?.[0]} · {/if}{#each row.parts as part}{#if part.kind === 'math'}<KatexRenderer content={part.value} />{:else if part.kind === 'keyword'}<strong>{part.value}</strong>{:else}{part.value}{/if}{/each}</div>
		</div>
	{/each}
</div>

<style>
	.algorithm-sheet { display: grid; row-gap: .2rem; padding: .65rem .15rem; line-height: 1.6; font-size: .875rem; border-block: 1px solid rgb(128 128 128 / .32); }
	.algorithm-row { display: grid; grid-template-columns: 3ch minmax(0,1fr); gap: .7rem; white-space: pre-wrap; overflow-wrap: anywhere; align-items: baseline; }
	.algorithm-row .wide { grid-column: 1 / -1; }
	.heading { padding-bottom: .32rem; margin-bottom: .15rem; border-bottom: 1px solid rgb(128 128 128 / .2); font-weight: 600; }
	.step { text-align: right; color: #737373; font-size: .8em; font-variant-numeric: tabular-nums; }
	:global(.dark) .step { color: #a3a3a3; }
	.algorithm-row strong { font-weight: 600; }
</style>
