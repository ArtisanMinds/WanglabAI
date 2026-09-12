<script lang="ts">
	import { getContext } from 'svelte';
	import { toast } from 'svelte-sonner';
	import Tooltip from '$lib/components/common/Tooltip.svelte';
	import Switch from '$lib/components/common/Switch.svelte';
	import Pencil from '$lib/components/icons/Pencil.svelte';
	import GarbageBin from '$lib/components/icons/GarbageBin.svelte';
	import ConnectionEditor from '$lib/components/ConnectionEditor.svelte';
	import ConfirmDialog from '$lib/components/common/ConfirmDialog.svelte';
	import { connectionModelDrafts } from '$lib/utils/model-connections';
	import type { ModelConnection, ModelConnectionConfig } from '$lib/utils/model-connections';

	const i18n = getContext('i18n');
	export let onDelete: () => Promise<void> | void = () => {};
	export let onSubmit: (connection: ModelConnection) => Promise<void> | void = () => {};
	export let url = '';
	export let key = '';
	export let config: ModelConnectionConfig = {};
	export let index = 0;

	let editing = false;
	let busy = false;
	let showDeleteConfirmDialog = false;
	$: enabled = config.enable ?? true;
	$: connectionModels = connectionModelDrafts(config);
	$: connectionName =
		config.name?.trim() ||
		(connectionModels.length > 0
			? connectionModels
					.slice(0, 2)
					.map((model) => model.name || model.id)
					.join(', ') + (connectionModels.length > 2 ? ` +${connectionModels.length - 2}` : '')
			: `${$i18n.t('Connection')} ${index + 1}`);
	const iconClass =
		'flex size-8 items-center justify-center rounded-lg text-gray-500 hover:bg-gray-100 dark:hover:bg-gray-800';

	const toggle = async (value: boolean) => {
		busy = true;
		try {
			await onSubmit({ url, key, config: { ...config, enable: value } });
		} catch (error) {
			enabled = config.enable ?? true;
			toast.error(String(error));
		} finally {
			busy = false;
		}
	};
</script>

<ConfirmDialog
	bind:show={showDeleteConfirmDialog}
	title={$i18n.t('Delete Connection')}
	on:confirm={async () => {
		try {
			await onDelete();
		} catch (error) {
			toast.error(String(error));
		}
	}}
/>

<section
	class="min-w-0 rounded-lg border border-gray-200 p-3 dark:border-gray-800"
	data-model-connection
>
	<div class="flex min-w-0 items-center gap-2">
		<button
			type="button"
			class="min-w-0 flex-1 text-start"
			aria-expanded={editing}
			aria-label={`${$i18n.t('Edit Connection')}: ${connectionName}`}
			on:click={() => {
				editing = !editing;
			}}
		>
			<div class="flex min-w-0 items-center gap-2">
				<span class="truncate text-sm font-medium" title={connectionName}>{connectionName}</span>
				<span
					class="size-2 shrink-0 rounded-full"
					class:bg-emerald-500={enabled}
					class:bg-gray-400={!enabled}
					aria-hidden="true"
				></span>
			</div>
			{#if !editing}<div class="mt-0.5 truncate text-xs text-gray-500" title={url}>
					{url}
				</div>{/if}
		</button>
		{#if !editing}
			<Tooltip content={$i18n.t('Edit Connection')}>
				<button
					type="button"
					class={iconClass}
					aria-label={$i18n.t('Edit Connection')}
					on:click={() => {
						editing = true;
					}}><Pencil className="size-4" /></button
				>
			</Tooltip>
			<Tooltip content={$i18n.t('Delete Connection')}>
				<button
					type="button"
					class={iconClass}
					aria-label={$i18n.t('Delete Connection')}
					on:click={() => {
						showDeleteConfirmDialog = true;
					}}><GarbageBin className="size-4" /></button
				>
			</Tooltip>
			<fieldset disabled={busy}>
				<Switch
					bind:state={enabled}
					tooltip={true}
					on:change={(event) => {
						void toggle(event.detail);
					}}
				/>
			</fieldset>
		{/if}
	</div>
	{#if editing}
		<div class="mt-3 border-t border-gray-100 pt-3 dark:border-gray-800">
			<ConnectionEditor
				connection={{ url, key, config }}
				onCancel={() => {
					editing = false;
				}}
				onSubmit={async (next) => {
					await onSubmit(next);
					editing = false;
				}}
			/>
		</div>
	{/if}
</section>
