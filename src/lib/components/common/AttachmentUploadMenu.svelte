<script lang="ts">
	import { getContext } from 'svelte';
	import { DropdownMenu } from 'bits-ui';
	import { flyAndScale } from '$lib/utils/transitions';
	import Tooltip from './Tooltip.svelte';
	import Paperclip from '$lib/components/icons/Clip.svelte';
	import Folder from '$lib/components/icons/Folder.svelte';

	const i18n = getContext('i18n');
	export let disabled = false;
	export let disabledReason = '';
	export let onFiles: () => void;
	export let onFolder: () => void;
</script>

<DropdownMenu.Root closeFocus={false}>
	<Tooltip content={disabled && disabledReason ? disabledReason : $i18n.t('Upload attachments')}>
		<DropdownMenu.Trigger {disabled} aria-label={$i18n.t('Upload attachments')}
			class="inline-flex size-8 shrink-0 items-center justify-center rounded-md text-gray-500 hover:bg-gray-100 hover:text-gray-900 data-[state=open]:bg-gray-100 disabled:opacity-40 dark:text-gray-400 dark:hover:bg-gray-800 dark:hover:text-gray-100 dark:data-[state=open]:bg-gray-800">
			<Paperclip className="size-4" />
		</DropdownMenu.Trigger>
	</Tooltip>
	<DropdownMenu.Content
		class="z-[9999] min-w-40 rounded-lg border border-gray-100 bg-white p-1 shadow-lg dark:border-gray-800 dark:bg-gray-850 dark:text-white"
		sideOffset={4} align="end" transition={flyAndScale}>
		<DropdownMenu.Item class="flex cursor-pointer select-none items-center gap-2 rounded-md px-2.5 py-2 text-sm outline-none data-[highlighted]:bg-gray-100 dark:data-[highlighted]:bg-gray-800" on:click={() => { if (!disabled) onFiles(); }}>
			<Paperclip className="size-4" />{$i18n.t('Upload files')}
		</DropdownMenu.Item>
		<DropdownMenu.Item class="flex cursor-pointer select-none items-center gap-2 rounded-md px-2.5 py-2 text-sm outline-none data-[highlighted]:bg-gray-100 dark:data-[highlighted]:bg-gray-800" on:click={() => { if (!disabled) onFolder(); }}>
			<Folder className="size-4" />{$i18n.t('Upload folder')}
		</DropdownMenu.Item>
	</DropdownMenu.Content>
</DropdownMenu.Root>
