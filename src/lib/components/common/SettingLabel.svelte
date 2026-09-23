<script lang="ts">
	import Tooltip from '$lib/components/common/Tooltip.svelte';
	import InfoCircle from '$lib/components/icons/InfoCircle.svelte';

	export let id: string | undefined = undefined;
	export let htmlFor: string | undefined = undefined;
	export let label: string;
	export let description: string | undefined = undefined;
</script>

<div class="flex min-w-0 items-center gap-1.5">
	{#if htmlFor}<label {id} for={htmlFor}>{label}</label>{:else}<span {id}>{label}</span>{/if}
	{#if description}
		<Tooltip content={description} className="flex shrink-0" allowHTML={false}>
			<button
				type="button"
				class="text-gray-400 hover:text-gray-600 dark:hover:text-gray-300"
				aria-label={description}
			>
				<InfoCircle className="size-3.5" />
			</button>
		</Tooltip>
	{/if}
</div>
