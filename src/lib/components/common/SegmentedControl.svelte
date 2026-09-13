<script lang="ts">
	export let labelledby: string | undefined = undefined;
	export let busy = false;
</script>

<div class="segmented" role="group" aria-labelledby={labelledby} aria-busy={busy || undefined}>
	<slot />
</div>

<style>
	.segmented { display: inline-flex; flex-wrap: wrap; flex-shrink: 0; max-width: 100%; padding: 3px; border-radius: 7px; background: #f3f4f6; }
	.segmented :global(button) { padding: 4px 10px; border-radius: 5px; font-size: 0.75rem; white-space: nowrap; color: #6b7280; }
	.segmented :global(button[aria-pressed='true']) { background: #fff; color: #111827; box-shadow: 0 1px 3px #00000014; }
	.segmented :global(button:disabled) { cursor: default; opacity: 0.5; }
	.segmented :global(button:focus-visible) { outline: 2px solid currentColor; outline-offset: 2px; }
	:global(.dark) .segmented { background: #262626; }
	:global(.dark) .segmented :global(button) { color: #a3a3a3; }
	:global(.dark) .segmented :global(button[aria-pressed='true']) { background: #404040; color: #f5f5f5; }
</style>
