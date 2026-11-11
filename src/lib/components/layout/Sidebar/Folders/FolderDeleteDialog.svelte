<script lang="ts">
	import { getContext } from 'svelte';
	import ConfirmDialog from '$lib/components/common/ConfirmDialog.svelte';

	const i18n = getContext('i18n');

	export let show = false;
	export let name = '';
	/** Conversations directly in this folder; they move up one level unless deleted. */
	export let chatCount = 0;
	export let onConfirm: (deleteContents: boolean) => void = () => {};

	let deleteContents = false;
	$: if (!show) deleteContents = false;
</script>

<ConfirmDialog
	bind:show
	title={$i18n.t('Delete folder?')}
	confirmLabel={$i18n.t('Delete')}
	on:confirm={() => onConfirm(chatCount > 0 && deleteContents)}
>
	<div class="text-sm text-gray-700 dark:text-gray-300 flex-1 mb-3">
		{#if chatCount > 0}
			{$i18n.t('Its {{COUNT}} conversations return to the chat list. Files in "{{NAME}}" move to the trash.', {
				COUNT: chatCount,
				NAME: name
			})}
		{:else}
			{$i18n.t('Files in "{{NAME}}" move to the trash.', { NAME: name })}
		{/if}
	</div>

	{#if chatCount > 0}
		<label class="flex items-center gap-1.5 text-xs text-gray-500">
			<input type="checkbox" bind:checked={deleteContents} />
			{$i18n.t('Also permanently delete these {{COUNT}} conversations', { COUNT: chatCount })}
		</label>
	{/if}
</ConfirmDialog>
