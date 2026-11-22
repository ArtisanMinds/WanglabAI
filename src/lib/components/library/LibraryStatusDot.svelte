<script context="module" lang="ts">
	import type { LibraryProcessing } from '$lib/apis/library';
	export const processingStyles: Record<LibraryProcessing, readonly [string, string]> = {
		done: ['bg-emerald-500', 'AI guide ready'],
		running: ['bg-orange-400', 'Processing'],
		failed: ['bg-red-500', 'Processing failed'],
		none: ['bg-gray-300 dark:bg-gray-600', 'Not processed yet']
	};
</script>

<script lang="ts">
	import type { Writable } from 'svelte/store';
	import type { i18n as I18n } from 'i18next';
	import { getContext } from 'svelte';
	import Tooltip from '$lib/components/common/Tooltip.svelte';
	const i18n = getContext<Writable<I18n>>('i18n');
	// Hangs in the parent's left gutter (parent: `relative pl-3.5`), centred on the first text-sm line.
	export let state: LibraryProcessing | undefined = 'none';
	export let jobStatus: string | undefined = undefined;
	$: [color, label] = processingStyles[state ?? 'none'];
</script>

<Tooltip as="span" className="absolute -left-1 top-[3px] flex size-3.5 items-center justify-center" content={$i18n.t(jobStatus === 'queued' ? 'Queued' : label)}>
	<span class="size-1.5 rounded-full {jobStatus === 'queued' ? 'border border-amber-500' : color}" role="img" aria-label={$i18n.t(jobStatus === 'queued' ? 'Queued' : label)}></span>
</Tooltip>
