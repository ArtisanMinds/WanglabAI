<script lang="ts">
	import { DropdownMenu } from 'bits-ui';
	import Fuse from 'fuse.js';
	import VirtualList from '@sveltejs/svelte-virtual-list';

	import { flyAndScale } from '$lib/utils/transitions';
	import { getContext, tick } from 'svelte';

	import { user, mobile, settings, type Model } from '$lib/stores';

	import ChevronDown from '$lib/components/icons/ChevronDown.svelte';
	import Search from '$lib/components/icons/Search.svelte';
	import Tooltip from '$lib/components/common/Tooltip.svelte';

	import ModelItem from './ModelItem.svelte';

	const i18n = getContext('i18n');
	type SelectorModel = Pick<Model, 'id' | 'name' | 'info'> & {
		tags?: Array<{ name: string }>;
	};
	type SelectorItem = {
		label: string;
		value: string;
		model: SelectorModel;
		[key: string]: unknown;
	};

	export let id = '';
	export let value = '';
	export let placeholder = $i18n.t('Select a model');
	export let searchEnabled = true;
	export let searchPlaceholder = $i18n.t('Search a model');

	export let items: SelectorItem[] = [];

	export let className = 'w-[32rem]';
	export let triggerClassName = 'text-lg';

	export let pinModelHandler: ((modelId: string) => void) | undefined = undefined;
	export let onSelect: (modelId: string) => void = () => {};

	let show = false;
	let tags: string[] = [];

	let selectedModel: SelectorItem | null = null;
	$: selectedModel = items.find((item) => item.value === value) ?? null;

	let searchValue = '';
	let searchInput: HTMLInputElement | null = null;

	let selectedTag = '';

	let selectedModelIdx = 0;

	const isHidden = (item: SelectorItem) =>
		Boolean((item.model.info?.meta as { hidden?: boolean } | undefined)?.hidden);

	$: visibleItems = items.filter((item) => !isHidden(item));
	$: showFilterChips = tags.length > 0;

	const fuse = new Fuse([], {
		keys: ['value', 'tags', 'modelName'],
		threshold: 0.4
	});
	let indexedItems: SelectorItem[] | null = null;
	let catalogRevision = 0;

	const toFuseItem = (item) => ({
		...item,
		modelName: item.model?.name,
		tags: (item.model?.tags ?? []).map((tag) => tag.name).join(' '),
		desc: item.model?.info?.meta?.description
	});

	$: if (items !== indexedItems) {
		indexedItems = items;
		fuse.setCollection(items.filter((item) => !isHidden(item)).map(toFuseItem));
		catalogRevision += 1;
	}

	$: tags = Array.from(
		new Set(
			visibleItems.flatMap((item) =>
				(item.model?.tags ?? []).map((tag) => String(tag.name).toLowerCase())
			)
		)
	).sort((a, b) => a.localeCompare(b));

	const matchesTag = (item: SelectorItem) =>
		!selectedTag ||
		(item.model?.tags ?? []).some(
			(tag) => String(tag.name).toLowerCase() === selectedTag.toLowerCase()
		);

	$: personalRanks = new Map([...new Set([...($settings.pinnedModels ?? []), ...($settings.modelOrder ?? [])])].map((id, index) => [id, index]));
	$: orderedItems = [...visibleItems].sort((a, b) => (personalRanks.get(a.value) ?? personalRanks.size) - (personalRanks.get(b.value) ?? personalRanks.size));
	$: filteredItems = (
		searchValue ? fuse.search(searchValue).map(({ item }) => item) : orderedItems
	).filter(matchesTag);
	$: virtualItems = filteredItems.map((item, index) => ({ item, index }));

	let lastFilterKey = '';
	let resetGeneration = 0;
	$: filterKey = `${catalogRevision}\u0000${value}\u0000${searchValue}\u0000${selectedTag}`;
	$: if (show && filterKey !== lastFilterKey) {
		lastFilterKey = filterKey;
		void resetView();
	}

	const getListViewport = () =>
		listContainer?.querySelector<HTMLElement>('svelte-virtual-list-viewport') ?? null;

	const scrollSelectedModelIntoView = async () => {
		await tick();

		const viewport = getListViewport();
		if (!viewport) {
			return;
		}

		const targetTop = selectedModelIdx * ITEM_HEIGHT;
		const targetBottom = targetTop + ITEM_HEIGHT;
		const viewportTop = viewport.scrollTop;
		const viewportBottom = viewportTop + LIST_HEIGHT;

		if (targetTop < viewportTop) {
			viewport.scrollTo({ top: targetTop, behavior: 'instant' });
		} else if (targetBottom > viewportBottom) {
			viewport.scrollTo({
				top: Math.max(0, targetBottom - LIST_HEIGHT),
				behavior: 'instant'
			});
		}
	};

	const resetView = async () => {
		const generation = ++resetGeneration;

		const selectedInFiltered = filteredItems.findIndex((item) => item.value === value);

		if (selectedInFiltered >= 0) {
			// The selected model is visible in the current filter
			selectedModelIdx = selectedInFiltered;
		} else {
			// The selected model is not visible, default to first item in filtered list
			selectedModelIdx = 0;
		}

		const targetScrollTop = Math.max(
			0,
			selectedModelIdx * ITEM_HEIGHT - LIST_HEIGHT / 2 + ITEM_HEIGHT / 2
		);
		await tick();
		if (generation !== resetGeneration || !show) return;
		getListViewport()?.scrollTo({ top: targetScrollTop, behavior: 'instant' });
	};

	const ITEM_HEIGHT = 42;
	const LIST_HEIGHT = 256;

	const LIST_HEIGHT_CSS = `${LIST_HEIGHT}px`;
	let listContainer: HTMLDivElement | null = null;
</script>

<DropdownMenu.Root
	bind:open={show}
	onOpenChange={(open) => {
		if (!open) return;
		searchValue = '';
		lastFilterKey = '';
		void tick().then(() => searchInput?.focus());
	}}
	closeFocus={false}
>
	<DropdownMenu.Trigger
		class="relative w-full {($settings?.highContrastMode ?? false)
			? ''
			: 'outline-hidden focus:outline-hidden'}"
		aria-label={selectedModel
			? $i18n.t('Selected model: {{modelName}}', { modelName: selectedModel.label })
			: placeholder}
		id="model-selector-{id}-button"
	>
		<div
			class="flex w-full text-left px-0.5 bg-transparent truncate {triggerClassName} justify-between {($settings?.highContrastMode ??
			false)
				? 'dark:placeholder-gray-100 placeholder-gray-800'
				: 'placeholder-gray-400'}"
			role="presentation"
		>
			{#if selectedModel}
				{selectedModel.label}
			{:else}
				{placeholder}
			{/if}
			<ChevronDown className=" self-center ml-2 size-3" strokeWidth="2.5" />
		</div>
	</DropdownMenu.Trigger>

	<DropdownMenu.Content
		class=" z-40 {$mobile
			? `w-full`
			: `${className}`} max-w-[calc(100vw-1rem)] justify-start rounded-2xl  bg-white dark:bg-gray-850 dark:text-white shadow-lg  outline-hidden"
		transition={flyAndScale}
		side="bottom"
		align={$mobile ? 'center' : 'start'}
		sideOffset={2}
		alignOffset={-1}
	>
		<slot>
			{#if searchEnabled}
				<div class="flex items-center gap-2.5 px-4.5 mt-3.5 mb-1.5">
					<Search className="size-4" strokeWidth="2.5" />

					<input
						id="model-search-input-{id}"
						bind:this={searchInput}
						bind:value={searchValue}
						class="w-full text-sm bg-transparent outline-hidden"
						placeholder={searchPlaceholder}
						autocomplete="off"
						aria-label={$i18n.t('Search In Models')}
						on:keydown={(e) => {
							let shouldScroll = false;
							if (e.code === 'Enter' && filteredItems.length > 0) {
								value = filteredItems[selectedModelIdx].value;
								show = false;
								onSelect(value);
								return; // dont need to scroll on selection
							} else if (e.code === 'ArrowDown') {
								e.stopPropagation();
								selectedModelIdx = Math.min(selectedModelIdx + 1, filteredItems.length - 1);
								shouldScroll = true;
							} else if (e.code === 'ArrowUp') {
								e.stopPropagation();
								selectedModelIdx = Math.max(selectedModelIdx - 1, 0);
								shouldScroll = true;
							} else {
								// if the user types something, reset to the top selection.
								selectedModelIdx = 0;
							}

							if (shouldScroll) void scrollSelectedModelIntoView();
						}}
					/>
				</div>
			{/if}

			<div class="px-2">
				{#if showFilterChips && visibleItems.length > 0}
					<div
						class=" flex w-full bg-white dark:bg-gray-850 overflow-x-auto scrollbar-none font-[450] mb-0.5"
						on:wheel={(e) => {
							if (e.deltaY !== 0) {
								e.preventDefault();
								e.currentTarget.scrollLeft += e.deltaY;
							}
						}}
					>
						<div
							class="flex gap-1 w-fit text-center text-sm rounded-full bg-transparent px-1.5 whitespace-nowrap"
						>
							<button
								class="min-w-fit outline-none px-1.5 py-0.5 {selectedTag === ''
									? ''
									: 'text-gray-300 dark:text-gray-600 hover:text-gray-700 dark:hover:text-white'} transition capitalize"
								aria-pressed={selectedTag === ''}
								on:click={() => {
									selectedTag = '';
								}}
							>
								{$i18n.t('All')}
							</button>

							{#each tags as tag}
								<Tooltip content={tag}>
									<button
										class="min-w-fit outline-none px-1.5 py-0.5 {selectedTag === tag
											? ''
											: 'text-gray-300 dark:text-gray-600 hover:text-gray-700 dark:hover:text-white'} transition capitalize"
										aria-pressed={selectedTag === tag}
										on:click={() => {
											selectedTag = tag;
										}}
									>
										{tag.length > 16 ? `${tag.slice(0, 16)}...` : tag}
									</button>
								</Tooltip>
							{/each}
						</div>
					</div>
				{/if}
			</div>

			<div class="px-2.5 group relative">
				{#if filteredItems.length === 0}
					{#if items.length === 0 && $user?.role === 'admin'}
						<div class="flex flex-col items-start justify-center py-6 px-4 text-start">
							<div class="text-sm font-medium text-gray-900 dark:text-gray-100 mb-1">
								{$i18n.t('No models available')}
							</div>
							<div class="text-xs text-gray-500 dark:text-gray-400 mb-4">
								{$i18n.t('Connect to an AI provider to start chatting')}
							</div>
							<a
								href="/admin/settings/connections"
								class="px-4 py-1.5 rounded-xl text-xs font-medium bg-gray-900 dark:bg-white text-white dark:text-gray-900 hover:bg-gray-800 dark:hover:bg-gray-100 transition"
								on:click={() => {
									show = false;
								}}
							>
								{$i18n.t('Manage Connections')}
							</a>
						</div>
					{:else}
						<div class="">
							<div class="block px-3 py-2 text-sm text-gray-700 dark:text-gray-100">
								{$i18n.t('No results found')}
							</div>
						</div>
					{/if}
				{:else}
					<div
						class="model-list"
						role="listbox"
						aria-label={$i18n.t('Available models')}
						bind:this={listContainer}
					>
						<VirtualList
							items={virtualItems}
							height={LIST_HEIGHT_CSS}
							itemHeight={ITEM_HEIGHT}
							let:item={row}
						>
							{#key row.item.value}
								<ModelItem
									{selectedModelIdx}
									item={row.item}
									index={row.index}
									{value}
									{pinModelHandler}
									onClick={() => {
										value = row.item.value;
										selectedModelIdx = row.index;

										show = false;
										onSelect(value);
									}}
								/>
							{/key}
						</VirtualList>
					</div>
				{/if}
			</div>

			<div class="mb-2.5"></div>

			<div class="hidden w-[42rem]"></div>
			<div class="hidden w-[32rem]"></div>
		</slot>
	</DropdownMenu.Content>
</DropdownMenu.Root>

<style>
	.model-list :global(svelte-virtual-list-viewport) {
		scrollbar-width: none;
	}

	.model-list :global(svelte-virtual-list-viewport::-webkit-scrollbar) {
		display: none;
	}
</style>
