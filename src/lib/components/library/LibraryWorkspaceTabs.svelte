<script lang="ts">
	import { getContext } from 'svelte';
	import type { Writable } from 'svelte/store';
	import type { i18n as I18n } from 'i18next';
	import { goto } from '$app/navigation';
	import SegmentedControl from '$lib/components/common/SegmentedControl.svelte';
	import StatusDot from '$lib/components/common/StatusDot.svelte';
	import { writingInvitationsContext, type WritingInvitations } from '$lib/stores/writingInvitations';

	export let group = '';
	export let writing = false;
	const i18n = getContext<Writable<I18n>>('i18n');
	const invitations = getContext<WritingInvitations>(writingInvitationsContext);

	function switchWorkspace(path: string) {
		const query = group ? `?${new URLSearchParams({ group })}` : '';
		void goto(path + query, { noScroll: true });
	}
</script>

<div class="workspace-tabs">
	<SegmentedControl>
		<button type="button" aria-pressed={!writing} on:click={() => { if (writing) switchWorkspace('/library'); }}>
			{$i18n.t('Book collection')}
		</button>
		<button type="button" class="flex items-center justify-center gap-1" aria-pressed={writing} on:click={() => { if (!writing) switchWorkspace('/library/tex'); }}>
			{#if $invitations.length}<StatusDot label={$i18n.t('Writing invitations')} />{/if}
			{$i18n.t('Writing')}
		</button>
	</SegmentedControl>
</div>

<style>
	.workspace-tabs :global(.segmented) { display: flex; }
	.workspace-tabs :global(.segmented button) { flex: 1 1 0; }
</style>
