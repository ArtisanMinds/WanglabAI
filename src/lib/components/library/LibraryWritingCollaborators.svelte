<script lang="ts">
	import { getContext } from 'svelte';
	import type { Writable } from 'svelte/store';
	import type { i18n as I18n } from 'i18next';
	import { Popover } from 'bits-ui';
	import type { Instance as TippyInstance } from 'tippy.js';
	import type { WritingCollaborator } from '$lib/apis/library/writing';
	import Tooltip from '$lib/components/common/Tooltip.svelte';

	let { members = [] } = $props<{ members?: WritingCollaborator[] }>();

	const i18n = getContext<Writable<I18n>>('i18n');
	const tooltipId = $props.id();
	let content = $state<HTMLDivElement>();
	let open = $state(false);
	let hoverTooltip: TippyInstance | undefined;
	let available = $state(0);
	const candidateWidths = $state([0, 0, 0, 0]);
	const names = $derived(members.map((member) => member.name || $i18n.t('Unknown user')));
	const listFormat = $derived(new Intl.ListFormat($i18n.language, { type: 'unit', style: 'short' }));
	const counts = $derived([3, 2].filter((count) => count <= names.length));
	const visible = $derived(counts.find((count) => candidateWidths[count] > 0 && candidateWidths[count] <= available) ?? 1);
</script>

{#snippet label(count: number)}
	<span class="min-w-0 truncate">{listFormat.format(names.slice(0, count))}</span>
	{#if names.length > count}<span class="shrink-0 tabular-nums">+{names.length - count}</span>{/if}
{/snippet}

{#snippet fullList()}
	<ul class="max-h-56 space-y-1 overflow-y-auto text-left text-sm">
		{#each members as member, index (member.user_id)}
			<li class="[overflow-wrap:anywhere]">{names[index]}</li>
		{/each}
	</ul>
{/snippet}

{#if names.length}
	<div class="relative min-w-0" bind:clientWidth={available}>
		{#if counts.length}
			<div class="pointer-events-none invisible absolute inset-0 overflow-hidden" aria-hidden="true">
				{#each counts as count (count)}
					<span class="flex w-max items-center gap-1.5" bind:clientWidth={candidateWidths[count]}>{@render label(count)}</span>
				{/each}
			</div>
		{/if}
		<Tooltip elementId={tooltipId} content={$i18n.t('Collaborators')} className="block" placement="bottom-start" touch={false} interactive
			tippyOptions={{ trigger: 'mouseenter', delay: [300, 120], maxWidth: 'min(20rem, calc(100vw - 2rem))', appendTo: () => document.body,
				onShow: (instance) => { hoverTooltip = instance; if (open) return false; } }}>
			<Popover.Root bind:open openFocus={() => content} onOpenChange={(value) => { if (value) hoverTooltip?.hide(); }}>
				<Popover.Trigger type="button" aria-label={$i18n.t('Show collaborators')} class="inline-flex max-w-full items-center gap-1.5 rounded text-left hover:underline">
					{@render label(visible)}
				</Popover.Trigger>
				<Popover.Content bind:el={content} role="dialog" aria-label={$i18n.t('Collaborators')} sideOffset={4} align="start"
					class="z-50 w-max max-w-[min(20rem,calc(100vw-2rem))] rounded-lg border border-gray-200 bg-white px-3 py-2 text-gray-800 shadow-lg dark:border-gray-800 dark:bg-gray-850 dark:text-gray-100">
					{@render fullList()}
				</Popover.Content>
			</Popover.Root>
			<div slot="tooltip" hidden><div id={tooltipId}>{@render fullList()}</div></div>
		</Tooltip>
	</div>
{:else}
	<span>{$i18n.t('No collaborators')}</span>
{/if}
