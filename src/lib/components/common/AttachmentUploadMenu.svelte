<script lang="ts">
	import { getContext } from 'svelte';
	import { DropdownMenu } from 'bits-ui';
	import { flyAndScale } from '$lib/utils/transitions';
	import Tooltip from './Tooltip.svelte';
	import Paperclip from '$lib/components/icons/Clip.svelte';
	import Folder from '$lib/components/icons/Folder.svelte';
	import Plus from '$lib/components/icons/Plus.svelte';

	const i18n = getContext('i18n');
	export let disabled = false;
	export let disabledReason = '';
	export let onFiles: () => void;
	export let onFolder: (() => void) | undefined = undefined;
	export let onNewFile: (() => void) | undefined = undefined;
	export let onNewFolder: (() => void) | undefined = undefined;
	export let triggerLabel: string | undefined = undefined;
	export let triggerText = '';
	export let newFileLabel = 'New file';
	export let portal: string | HTMLElement | undefined = undefined;
	const itemClass = 'flex cursor-pointer select-none items-center gap-2 rounded-md px-2.5 py-2 text-sm outline-none data-[highlighted]:bg-gray-100 dark:data-[highlighted]:bg-gray-800';
	$: label = triggerLabel ?? (onNewFile || onNewFolder ? 'File actions' : 'Upload attachments');
</script>

<DropdownMenu.Root {portal} closeFocus={false}>
	<Tooltip content={disabled && disabledReason ? disabledReason : $i18n.t(label)}>
		<DropdownMenu.Trigger {disabled} aria-disabled={disabled} data-disabled={disabled ? '' : undefined} aria-label={$i18n.t(label)}
			class="inline-flex h-8 shrink-0 items-center justify-center rounded-md text-gray-500 hover:bg-gray-100 hover:text-gray-900 data-[state=open]:bg-gray-100 disabled:opacity-40 dark:text-gray-400 dark:hover:bg-gray-800 dark:hover:text-gray-100 dark:data-[state=open]:bg-gray-800 {triggerText ? 'gap-1 px-2 text-sm' : 'w-8'}">
			{#if onNewFile || onNewFolder}<Plus className="size-4" />{:else}<Paperclip className="size-4" />{/if}
			{#if triggerText}{$i18n.t(triggerText)}{/if}
		</DropdownMenu.Trigger>
	</Tooltip>
	<DropdownMenu.Content
		class="z-[9999] min-w-40 rounded-lg border border-gray-100 bg-white p-1 shadow-lg dark:border-gray-800 dark:bg-gray-850 dark:text-white"
		sideOffset={4} align="end" transition={portal ? undefined : flyAndScale}>
		{#each [{ label: newFileLabel, action: onNewFile, icon: Plus }, { label: 'New folder', action: onNewFolder, icon: Folder }] as item}
			{#if item.action}<DropdownMenu.Item class={itemClass} on:click={() => { if (!disabled) item.action?.(); }}>
				<svelte:component this={item.icon} className="size-4" />{$i18n.t(item.label)}
			</DropdownMenu.Item>{/if}
		{/each}
		<slot name="beforeUploads" {itemClass} />
		<DropdownMenu.Item class={itemClass} on:click={() => { if (!disabled) onFiles(); }}>
			<Paperclip className="size-4" />{$i18n.t('Upload files')}
		</DropdownMenu.Item>
		{#if onFolder}<DropdownMenu.Item class={itemClass} on:click={() => { if (!disabled) onFolder?.(); }}>
			<Folder className="size-4" />{$i18n.t('Upload folder')}
		</DropdownMenu.Item>{/if}
	</DropdownMenu.Content>
</DropdownMenu.Root>
