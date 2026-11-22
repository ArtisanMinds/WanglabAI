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
	import { TriangleAlert } from 'lucide-svelte';

	type MenuAction = { id: string; label: string; icon: any; notice?: string };

	export let name: string;
	export let directory = false;
	export let native = false;
	export let readOnly = false;
	export let trash = false;
	export let disabled = false;
	export let allowMove = true;
	/** Extra items shown before Move/Delete; baseActions=false shows only these. */
	export let extraActions: MenuAction[] = [];
	export let baseActions = true;
	export let triggerLabel = 'File actions for {{name}}';
	export let actionLabels: Record<string, string> = {};
	export let portal: string | HTMLElement | undefined = undefined;
	const i18n = getContext('i18n');
	const dispatch = createEventDispatcher();
	let open = false;
	let actions: MenuAction[];
	$: actions = trash
		? [
				{ id: 'restore', label: 'Restore', icon: ArrowUturnLeft },
				{ id: 'delete', label: 'Delete', icon: GarbageBin }
			]
		: !baseActions
			? extraActions
			: [
					{ id: 'open', label: directory ? 'Open' : 'Preview', icon: directory ? Folder : Eye },
					...(!native && !readOnly
						? [
								{ id: 'rename', label: 'Rename', icon: Pencil }
							]
						: []),
					...extraActions,
					...(!readOnly && allowMove ? [{ id: 'move', label: 'Move to folder', icon: Folder }] : []),
					...(!readOnly ? [{ id: 'delete', label: 'Delete', icon: GarbageBin }] : [])
				];
</script>

<DropdownMenu.Root bind:open {portal} closeFocus={false}>
	<Tooltip content={$i18n.t('More')}>
		<DropdownMenu.Trigger
			{disabled}
			aria-disabled={disabled}
			data-disabled={disabled ? '' : undefined}
			aria-label={$i18n.t(triggerLabel, { name })}
			class="inline-flex size-8 shrink-0 items-center justify-center rounded-md text-gray-500 hover:bg-gray-100 hover:text-gray-900 data-[state=open]:bg-gray-100 disabled:opacity-40 dark:text-gray-400 dark:hover:bg-gray-800 dark:hover:text-gray-100 dark:data-[state=open]:bg-gray-800"
		>
			<EllipsisHorizontal className="size-4" />
		</DropdownMenu.Trigger>
	</Tooltip>
	<DropdownMenu.Content
		class="z-[9999] min-w-44 rounded-lg border border-gray-100 bg-white p-1 shadow-lg dark:border-gray-800 dark:bg-gray-850 dark:text-white"
		sideOffset={4}
		align="end"
		transition={typeof portal === 'object' ? undefined : flyAndScale}
	>
		{#each actions as action}
			{#if action.id === 'delete'}<DropdownMenu.Separator
					class="my-1 border-t border-gray-100 dark:border-gray-800"
				/>{/if}
			<DropdownMenu.Item
				class="group/menu-item relative flex cursor-pointer select-none items-center gap-2 rounded-md px-2.5 py-2 text-sm outline-none data-[highlighted]:bg-gray-100 dark:data-[highlighted]:bg-gray-800 {action.id ===
				'delete'
					? 'text-red-600 dark:text-red-400'
					: ''}"
				on:click={() => dispatch('action', action.id)}
			>
				<span aria-hidden="true" class="grid size-4 shrink-0 place-items-center [&>svg]:size-4"><svelte:component this={action.icon} className="size-4" /></span>
				{$i18n.t(actionLabels[action.id] ?? action.label)}
				{#if action.notice}
					<TriangleAlert size={14} class="ml-auto shrink-0 text-amber-700 dark:text-amber-400" aria-hidden="true" />
					<span class="sr-only">{$i18n.t(action.notice)}</span>
					<span aria-hidden="true" class="pointer-events-none absolute right-0 top-full z-10 hidden w-max max-w-[min(15rem,calc(100vw-1rem))] rounded-md bg-gray-900 px-2 py-1 text-xs text-white shadow-md group-hover/menu-item:block group-focus/menu-item:block dark:bg-gray-100 dark:text-gray-900">{$i18n.t(action.notice)}</span>
				{/if}
			</DropdownMenu.Item>
		{/each}
	</DropdownMenu.Content>
</DropdownMenu.Root>
