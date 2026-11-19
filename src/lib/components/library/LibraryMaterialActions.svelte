<script lang="ts">
	import { getContext } from 'svelte';
	import type { Writable } from 'svelte/store';
	import type { i18n as I18n } from 'i18next';
	import MessageSquare from '$lib/components/icons/ChatBubbleOval.svelte';
	import Spinner from '$lib/components/common/Spinner.svelte';
	import Tooltip from '$lib/components/common/Tooltip.svelte';
	export let label: string;
	export let page: number;
	export let busy = false;
	export let disabled = false;
	export let onAsk: () => void;
	const i18n = getContext<Writable<I18n>>('i18n');
</script>

<div class="flex items-center gap-1 text-gray-600 dark:text-gray-300">
	<span class="min-w-0 truncate px-2 text-xs text-gray-500">{label} · {$i18n.t('Reading page {{number}}', { number: page })}</span>
	<Tooltip content={$i18n.t('Add evidence to draft')}>
		<button type="button" class="flex shrink-0 items-center gap-1.5 whitespace-nowrap rounded-lg px-2 py-1.5 text-xs hover:bg-gray-100 disabled:opacity-40 dark:hover:bg-gray-800" {disabled} on:click={onAsk}>
			{#if busy}<Spinner className="size-3.5" />{:else}<MessageSquare className="size-3.5" />{/if}{$i18n.t('Q&A')}
		</button>
	</Tooltip>
</div>
