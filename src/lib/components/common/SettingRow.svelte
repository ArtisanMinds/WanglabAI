<script lang="ts">
	export let align: 'center' | 'start' = 'center';
	export let className = '';
	export let hover = false;
</script>

<div
	class="setting-row {align === 'start' ? 'items-start' : 'items-center'} {hover
		? 'rounded-lg px-2 transition-colors hover:bg-gray-50/70 dark:hover:bg-gray-850/50'
		: ''} {className}"
>
	<slot />
</div>

<style>
	.setting-row {
		display: flex;
		justify-content: space-between;
		gap: 1rem;
		min-height: 2.5rem;
		font-size: 0.8125rem;
	}

	@media (max-width: 640px) {
		.setting-row {
			flex-wrap: wrap;
			gap: 0.5rem;
		}
	}
</style>
