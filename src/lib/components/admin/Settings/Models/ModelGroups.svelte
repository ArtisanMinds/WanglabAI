<script lang="ts">
	import { getContext } from 'svelte';
	import Sortable from 'sortablejs';
	import { toast } from 'svelte-sonner';
	import { compressImage } from '$lib/utils';
	import {
		groupModelDirectory,
		DEFAULT_MODEL_GROUP_ICON,
		modelGroupKey,
		modelGroupName,
		normalizeModelGroup,
		type ModelGroupConfig
	} from '$lib/utils/model-groups';
	import ChevronDown from '$lib/components/icons/ChevronDown.svelte';
	import EllipsisVertical from '$lib/components/icons/EllipsisVertical.svelte';
	import ArrowPath from '$lib/components/icons/ArrowPath.svelte';
	import Plus from '$lib/components/icons/Plus.svelte';
	import XMark from '$lib/components/icons/XMark.svelte';
	import Photo from '$lib/components/icons/Photo.svelte';
	import Pencil from '$lib/components/icons/Pencil.svelte';
	import Check from '$lib/components/icons/Check.svelte';
	import Tooltip from '$lib/components/common/Tooltip.svelte';

	const i18n = getContext('i18n');
	export let catalog = [];
	export let groups: ModelGroupConfig[] = [];
	export let renames: Record<string, string> = {};
	export let modelIds: string[] = [];
	export let uploading = false;
	let newGroup = '';
	let expanded = new Set<string>();
	let uploadInput: HTMLInputElement;
	let uploadGroup = '';
	let editingGroup = '';
	let editedName = '';
	$: previewCatalog = catalog.map((model) => {
		const name = renames[modelGroupName(model)];
		if (!name) return model;
		return { ...model, info: { ...model.info, meta: { ...(model.info?.meta ?? model.meta), tags: [{ name }] } } };
	});
	$: displayGroups = groupModelDirectory(previewCatalog, groups, modelIds);

	const renameGroup = () => {
		if (!editedName.trim()) return;
		const name = normalizeModelGroup(editedName);
		if (groups.some((group) => group.name !== editingGroup && modelGroupKey(group.name) === modelGroupKey(name))) {
			toast.error($i18n.t('Model group already exists'));
			return;
		}
		const next = { ...renames };
		const sources = Object.keys(next).filter((source) => next[source] === editingGroup);
		for (const source of sources.length ? sources : [editingGroup]) {
			if (source === name) delete next[source];
			else next[source] = name;
		}
		renames = next;
		groups = groups.map((group) => group.name === editingGroup ? { ...group, name } : group);
		if (expanded.has(editingGroup)) {
			expanded.delete(editingGroup);
			expanded = new Set([...expanded, name]);
		}
		editingGroup = '';
	};

	const moveGroup = (from: number, to: number) => {
		const reordered = displayGroups.map(({ name, icon_url }) => ({ name, icon_url }));
		const [group] = reordered.splice(from, 1);
		reordered.splice(to, 0, group);
		groups = reordered;
	};

	const moveModel = (group, from: number, to: number) => {
		const reordered = group.models.map((model) => model.id);
		const [id] = reordered.splice(from, 1);
		reordered.splice(to, 0, id);
		modelIds = displayGroups.flatMap((entry) =>
			entry.name === group.name ? reordered : entry.models.map((model) => model.id)
		);
	};

	const sortableList = (
		node: HTMLElement,
		options: { handle: string; move: (from: number, to: number) => void }
	) => {
		const sortable = new Sortable(node, {
			animation: 150,
			draggable: '> [data-sort-item]',
			handle: options.handle,
			forceFallback: true,
			fallbackOnBody: true,
			fallbackTolerance: 4,
			ghostClass: 'model-order-ghost',
			onEnd: ({ oldIndex, newIndex, item }) => {
				if (oldIndex == null || newIndex == null || oldIndex === newIndex) return;
				// Svelte applies the new keyed order after Sortable restores its DOM move.
				item.remove();
				node.insertBefore(item, node.children[oldIndex] ?? null);
				options.move(oldIndex, newIndex);
			}
		});
		return {
			update(next: typeof options) {
				options = next;
			},
			destroy() {
				sortable.destroy();
			}
		};
	};

	const reorderWithKeys = (
		event: KeyboardEvent,
		index: number,
		size: number,
		move: (from: number, to: number) => void
	) => {
		if (event.key !== 'ArrowUp' && event.key !== 'ArrowDown') return;
		event.preventDefault();
		const next = index + (event.key === 'ArrowUp' ? -1 : 1);
		if (next >= 0 && next < size) move(index, next);
	};

	const setIcon = (name: string, icon: string | null) => {
		groups = groups.map((group) => (group.name === name ? { ...group, icon_url: icon } : group));
	};

	const uploadIcon = (event: Event) => {
		const input = event.currentTarget as HTMLInputElement;
		const file = input.files?.[0];
		if (!file) return;
		uploading = true;
		const name = uploadGroup;
		const reader = new FileReader();
		reader.onload = async () => {
			try {
				const source = String(reader.result);
				const raster =
					file.type === 'image/svg+xml'
						? String(await compressImage(source, undefined, undefined))
						: source;
				setIcon(name, String(await compressImage(raster, 128, 128)));
			} catch {
				toast.error($i18n.t('Failed to upload image'));
			} finally {
				uploading = false;
			}
		};
		reader.onerror = () => {
			uploading = false;
			toast.error($i18n.t('Failed to upload image'));
		};
		reader.readAsDataURL(file);
		input.value = '';
	};

	const addGroup = () => {
		const name = normalizeModelGroup(newGroup);
		if (groups.some((group) => modelGroupKey(group.name) === modelGroupKey(name))) {
			toast.error($i18n.t('Model group already exists'));
			return;
		}
		groups = [...groups, { name }];
		newGroup = '';
	};
</script>

<input
	type="file"
	accept="image/png,image/jpeg,image/webp,image/gif,image/svg+xml"
	bind:this={uploadInput}
	on:change={uploadIcon}
	hidden
/>

<div class="flex min-w-0 items-center gap-1 pb-2">
	<input
		class="w-48 max-w-full min-w-0 bg-transparent px-1 py-1.5 text-sm outline-hidden"
		placeholder={$i18n.t('Group name')}
		aria-label={$i18n.t('Group name')}
		maxlength="128"
		bind:value={newGroup}
		on:keydown={(event) => {
			if (event.key === 'Enter') {
				event.preventDefault();
				if (newGroup.trim()) addGroup();
			}
		}}
	/>
	<Tooltip content={$i18n.t('Add model group')}>
		<button
			type="button"
			class="size-8 grid place-items-center rounded-lg hover:bg-gray-100 dark:hover:bg-gray-800 disabled:opacity-30"
			aria-label={$i18n.t('Add model group')}
			disabled={!newGroup.trim()}
			on:click={addGroup}
		>
			<Plus className="size-4" />
		</button>
	</Tooltip>
</div>

<div class="divide-y divide-gray-100 dark:divide-gray-800" use:sortableList={{ handle: '.group-order-handle', move: moveGroup }}>
	{#each displayGroups as group, groupIndex (group.name)}
		<div class="py-1.5 min-w-0" data-sort-item>
			<div class="flex min-w-0 items-center gap-2">
				<button type="button"
					class="group-order-handle grid size-7 shrink-0 cursor-grab touch-none place-items-center rounded-md text-gray-400 hover:bg-gray-100 active:cursor-grabbing dark:hover:bg-gray-800"
					aria-label={$i18n.t('Drag to reorder') + ': ' + group.name}
					title={$i18n.t('Drag to reorder')}
					on:keydown={(event) => reorderWithKeys(event, groupIndex, displayGroups.length, moveGroup)}>
					<EllipsisVertical className="size-4" />
				</button>
				<Tooltip content={$i18n.t('Upload group icon')}>
					<button
						type="button"
						class="group relative size-7 shrink-0 rounded-md overflow-hidden hover:bg-gray-100 dark:hover:bg-gray-800"
						aria-label={$i18n.t('Upload group icon')}
						disabled={uploading}
						on:click={() => {
							uploadGroup = group.name;
							uploadInput.click();
						}}
					>
						<img
							src={group.icon_url || DEFAULT_MODEL_GROUP_ICON}
							alt=""
							class="size-7 rounded-sm object-contain group-hover:opacity-30"
						/>
						<span class="absolute inset-0 hidden group-hover:grid place-items-center">
							<Photo className="size-4" />
						</span>
					</button>
				</Tooltip>
				{#if editingGroup === group.name}
					<input class="min-w-0 max-w-56 flex-1 bg-transparent py-1 text-sm outline-hidden"
						aria-label={$i18n.t('Group name')} bind:value={editedName} maxlength="128"
						on:keydown={(event) => {
							if (event.key === 'Enter') { event.preventDefault(); renameGroup(); }
							if (event.key === 'Escape') editingGroup = '';
						}} />
					<button type="button" class="size-7 shrink-0 grid place-items-center rounded-md hover:bg-gray-100 dark:hover:bg-gray-800 disabled:opacity-30" aria-label={$i18n.t('Save')} title={$i18n.t('Save')} disabled={!editedName.trim()} on:click={renameGroup}><Check className="size-4" /></button>
					<button type="button" class="size-7 shrink-0 grid place-items-center rounded-md hover:bg-gray-100 dark:hover:bg-gray-800" aria-label={$i18n.t('Cancel')} title={$i18n.t('Cancel')} on:click={() => (editingGroup = '')}><XMark className="size-4" /></button>
				{:else}
				<button
					type="button"
					class="flex min-w-0 flex-1 items-center gap-2 py-1 text-left text-sm font-medium"
					aria-expanded={expanded.has(group.name)}
					on:click={() => {
						if (expanded.has(group.name)) expanded.delete(group.name);
						else expanded.add(group.name);
						expanded = new Set(expanded);
					}}
				>
					<span class="truncate">{group.name}</span>
					<span class="text-xs font-normal text-gray-500">{group.models.length}</span>
					<ChevronDown
						className="size-3 shrink-0 transition-transform {expanded.has(group.name)
							? 'rotate-180'
							: ''}"
					/>
				</button>
				<Tooltip content={$i18n.t('Rename')}>
					<button type="button" class="size-7 shrink-0 grid place-items-center rounded-md hover:bg-gray-100 dark:hover:bg-gray-800" aria-label={$i18n.t('Rename') + ': ' + group.name}
						on:click={() => { editingGroup = group.name; editedName = group.name; }}><Pencil className="size-3.5" /></button>
				</Tooltip>
				{/if}
				{#if group.icon_url}
					<Tooltip content={$i18n.t('Reset Image')}>
						<button
							type="button"
							class="size-7 grid place-items-center rounded-md hover:bg-gray-100 dark:hover:bg-gray-800"
							aria-label={$i18n.t('Reset Image')}
							on:click={() => setIcon(group.name, null)}
						>
							<ArrowPath className="size-3.5" />
						</button>
					</Tooltip>
				{/if}
			</div>
			{#if expanded.has(group.name)}
				<div class="pt-1 pl-9" use:sortableList={{ handle: '.model-order-handle', move: (from, to) => moveModel(group, from, to) }}>
					{#each group.models as model, index (model.id)}
						<div class="flex min-w-0 items-center gap-2 py-0.5" data-sort-item>
							<button type="button"
								class="model-order-handle grid size-7 shrink-0 cursor-grab touch-none place-items-center rounded-md text-gray-400 hover:bg-gray-100 active:cursor-grabbing dark:hover:bg-gray-800"
								aria-label={$i18n.t('Drag to reorder') + ': ' + (model.name ?? model.id)}
								title={$i18n.t('Drag to reorder')}
								on:keydown={(event) => reorderWithKeys(event, index, group.models.length, (from, to) => moveModel(group, from, to))}>
								<EllipsisVertical className="size-4" />
							</button>
							<span class="min-w-0 flex-1 truncate text-sm" title={model.id}
								>{model.name ?? model.id}</span
							>
						</div>
					{/each}
				</div>
			{/if}
		</div>
	{/each}
</div>

<style>
	:global(.model-order-ghost) {
		opacity: 0.2;
	}
</style>
