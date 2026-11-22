<script lang="ts">
	export let title: string;
	export let subtitle = '';
	export let titleTooltip: string | undefined = undefined;
	export let subtitleTooltip: string | undefined = undefined;
	export let level: 'h1' | 'h2' = 'h2';
	export let group = false;
	export let standalone = false;
</script>

<div class="flex min-w-0 items-center gap-2.5 {standalone ? 'min-h-[3.75rem] shrink-0 px-4 py-3 md:px-6' : 'min-h-9'}">
	<slot name="leading">
		<div class="flex size-8 shrink-0 items-center justify-center rounded-lg {group ? 'bg-blue-500/10 text-blue-600 dark:text-blue-400' : 'bg-gray-100 text-gray-500 dark:bg-gray-850'}">
			<slot name="icon" />
		</div>
	</slot>
	<div class="min-w-0 flex-1 self-start">
		<div class="group/heading-title flex h-5 min-w-0 items-center gap-1.5">
			<svelte:element this={level} class="truncate text-sm font-semibold" title={titleTooltip}>{title}</svelte:element>
			<slot name="badge" />
		</div>
		{#if subtitle}<p class="h-4 truncate text-xs leading-4 text-gray-500" title={subtitleTooltip}>{subtitle}</p>{/if}
	</div>
	<slot name="actions" />
</div>
