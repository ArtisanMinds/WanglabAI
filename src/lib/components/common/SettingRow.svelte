<script lang="ts">
	export let align: 'center' | 'start' = 'center';
	export let className = '';
</script>

<div class="setting-row {align === 'start' ? 'items-start' : 'items-center'} {className}">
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
