<script lang="ts">
	import { getContext, createEventDispatcher } from 'svelte';
	import { DropdownMenu } from 'bits-ui';
	import { flyAndScale } from '$lib/utils/transitions';
	import Tooltip from '$lib/components/common/Tooltip.svelte';
	import EllipsisHorizontal from '$lib/components/icons/EllipsisHorizontal.svelte';
	import ArrowUturnLeft from '$lib/components/icons/ArrowUturnLeft.svelte';
	import Folder from '$lib/components/icons/Folder.svelte';
	import Pencil from '$lib/components/icons/Pencil.svelte';
	import GarbageBin from '$lib/components/icons/GarbageBin.svelte';
	import Eye from '$lib/components/icons/Eye.svelte';

	export let name: string;
	export let directory = false;
	export let native = false;
	export let readOnly = false;
	export let trash = false;
	export let disabled = false;
	export let allowMove = true;
	const i18n = getContext('i18n');
	const dispatch = createEventDispatcher();
	let open = false;
	$: actions = trash
		? [
				{ id: 'restore', label: 'Restore', icon: ArrowUturnLeft },
				{ id: 'delete', label: 'Delete', icon: GarbageBin }
			]
		: [
				{ id: 'open', label: directory ? 'Open' : 'Preview', icon: directory ? Folder : Eye },
				...(!native && !readOnly
					? [
							{ id: 'rename', label: 'Rename', icon: Pencil }
						]
					: []),
				...(!readOnly && allowMove ? [{ id: 'move', label: 'Move to folder', icon: Folder }] : []),
				...(!readOnly ? [{ id: 'delete', label: 'Delete', icon: GarbageBin }] : [])
			];
</script>

<DropdownMenu.Root bind:open closeFocus={false}>
	<Tooltip content={$i18n.t('More')}>
		<DropdownMenu.Trigger
			{disabled}
			aria-label={$i18n.t('File actions for {{name}}', { name })}
			class="inline-flex size-8 shrink-0 items-center justify-center rounded-md text-gray-500 hover:bg-gray-100 hover:text-gray-900 data-[state=open]:bg-gray-100 disabled:opacity-40 dark:text-gray-400 dark:hover:bg-gray-800 dark:hover:text-gray-100 dark:data-[state=open]:bg-gray-800"
		>
			<EllipsisHorizontal className="size-4" />
		</DropdownMenu.Trigger>
	</Tooltip>
	<DropdownMenu.Content
		class="z-[9999] min-w-44 rounded-lg border border-gray-100 bg-white p-1 shadow-lg dark:border-gray-800 dark:bg-gray-850 dark:text-white"
		sideOffset={4}
		align="end"
		transition={flyAndScale}
	>
		{#each actions as action}
			{#if action.id === 'delete'}<DropdownMenu.Separator
					class="my-1 border-t border-gray-100 dark:border-gray-800"
				/>{/if}
			<DropdownMenu.Item
				class="flex cursor-pointer select-none items-center gap-2 rounded-md px-2.5 py-2 text-sm outline-none data-[highlighted]:bg-gray-100 dark:data-[highlighted]:bg-gray-800 {action.id ===
				'delete'
					? 'text-red-600 dark:text-red-400'
					: ''}"
				on:click={() => dispatch('action', action.id)}
			>
				<svelte:component this={action.icon} className="size-4 shrink-0" />
				{$i18n.t(action.label)}
			</DropdownMenu.Item>
		{/each}
	</DropdownMenu.Content>
</DropdownMenu.Root>
