<script lang="ts">
	import { getContext } from 'svelte';
	import Modal from '$lib/components/common/Modal.svelte';
	import XMark from '$lib/components/icons/XMark.svelte';
	import ConnectionEditor from '$lib/components/ConnectionEditor.svelte';
	import type { ModelConnection } from '$lib/utils/model-connections';

	const i18n = getContext('i18n');
	export let show = false;
	export let edit = false;
	export let direct = false;
	export let connection: ModelConnection | null = null;
	export let onSubmit: (connection: ModelConnection) => Promise<void> | void = () => {};
	export let onDelete: () => void = () => {};
</script>

<Modal size="lg" bind:show>
	<div class="p-5 dark:text-gray-100">
		<div class="mb-4 flex items-center justify-between gap-3">
			<h1 class="text-lg font-medium">{$i18n.t(edit ? 'Edit Connection' : 'Add Connection')}</h1>
			<button
				type="button"
				class="flex size-8 items-center justify-center rounded-lg hover:bg-gray-100 dark:hover:bg-gray-800"
				aria-label={$i18n.t('Close modal')}
				on:click={() => {
					show = false;
				}}
			>
				<XMark className="size-5" />
			</button>
		</div>
		{#if show}
			<ConnectionEditor
				{connection}
				{direct}
				onCancel={() => {
					show = false;
				}}
				onSubmit={async (next) => {
					await onSubmit(next);
					show = false;
				}}
			/>
		{/if}
		{#if edit}
			<button
				type="button"
				class="mt-3 text-sm text-red-600 dark:text-red-400"
				on:click={() => {
					onDelete();
					show = false;
				}}>{$i18n.t('Delete Connection')}</button
			>
		{/if}
	</div>
</Modal>
