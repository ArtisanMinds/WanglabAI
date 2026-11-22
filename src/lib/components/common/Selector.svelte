<script lang="ts">
	import { Select } from 'bits-ui';

	import { flyAndScale } from '$lib/utils/transitions';

	import { createEventDispatcher, getContext } from 'svelte';
	import ChevronDown from '../icons/ChevronDown.svelte';
	import Check from '../icons/Check.svelte';
	import Search from '../icons/Search.svelte';

	const i18n = getContext('i18n');
	const dispatch = createEventDispatcher();

	export let value = '';
	export let placeholder = $i18n.t('Select a model');
	export let searchEnabled = true;
	export let searchPlaceholder = $i18n.t('Search a model');
	export let triggerClassName = '';
	export let contentClassName = '';
	export let ariaLabel = placeholder;
	export let onSelect: (value: string) => void = () => {};

	export let items: {value: string; label: string; keywords?: string}[] = [
		{ value: 'mango', label: 'Mango' },
		{ value: 'watermelon', label: 'Watermelon' },
		{ value: 'apple', label: 'Apple' },
		{ value: 'pineapple', label: 'Pineapple' },
		{ value: 'orange', label: 'Orange' }
	];

	let searchValue = '';
	let triggerElement: HTMLButtonElement | undefined;
	let portalTarget: HTMLElement | undefined;

	// Keep menus within the modal's focus trap, outside its scrolling content.
	$: portalTarget = triggerElement?.closest('.modal')?.firstElementChild as
		| HTMLElement
		| undefined;
	$: selectedItem = items.find((item) => item.value === value) ?? { value: '', label: placeholder };

	$: filteredItems = searchValue
		? items.filter((item) =>
				`${item.label} ${item.value} ${item.keywords ?? ''}`.toLowerCase().includes(searchValue.trim().toLowerCase())
			)
		: items;
</script>

<Select.Root
	{items}
	portal={portalTarget}
	typeahead={false}
	onOpenChange={() => {
		searchValue = '';
	}}
	selected={selectedItem}
	onSelectedChange={(selectedItem) => {
		if (!selectedItem || selectedItem.value === value) return;
		value = selectedItem.value;
		onSelect(value);
		dispatch('select', value);
	}}
>
	<Select.Trigger
		bind:el={triggerElement}
		class="relative flex w-full items-center gap-1 rounded-xl bg-gray-50 px-3 py-2 text-left dark:bg-gray-850 {triggerClassName}"
		aria-label={ariaLabel}
	>
		<Select.Value
			class="inline-flex h-input min-w-0 flex-1 truncate bg-transparent text-sm outline-hidden placeholder-gray-400 focus:outline-hidden"
			{placeholder}
		/>
		<ChevronDown className="size-3.5 shrink-0" strokeWidth="2.5" />
	</Select.Trigger>
	<Select.Content
		class="z-50 w-full max-w-[calc(100vw-1rem)] rounded-2xl border border-gray-100 bg-white shadow-lg outline-hidden dark:border-gray-800 dark:bg-gray-850 dark:text-white {contentClassName}"
		transition={flyAndScale}
		sideOffset={4}
		sameWidth={true}
		align="start"
		fitViewport={true}
	>
		<slot>
			{#if searchEnabled}
				<div class="mt-3.5 mb-2 flex items-center gap-2.5 px-4">
					<Search className="size-4" strokeWidth="2.5" />

					<input
						bind:value={searchValue}
						class="w-full text-sm bg-transparent outline-hidden"
						placeholder={searchPlaceholder}
						autocomplete="off"
						on:keydown={(event) => {
							if (!['Escape', 'Tab', 'ArrowUp', 'ArrowDown'].includes(event.key)) {
								event.stopPropagation();
							}
						}}
					/>
				</div>

				<hr class="border-gray-100/30 dark:border-gray-850/30" />
			{/if}

			<div class="my-2 max-h-64 overflow-y-auto px-2">
				{#each filteredItems as item}
					<Select.Item
						class="flex w-full cursor-pointer select-none items-center rounded-xl px-3 py-2 text-sm text-gray-700 outline-hidden transition-colors hover:bg-gray-100 data-highlighted:bg-gray-100 dark:text-gray-100 dark:hover:bg-gray-800 dark:data-highlighted:bg-gray-800"
						value={item.value}
						label={item.label}
					>
						{item.label}

						{#if value === item.value}
							<div class="ml-auto">
								<Check />
							</div>
						{/if}
					</Select.Item>
				{:else}
					<div>
						<div class="block px-5 py-2 text-sm text-gray-700 dark:text-gray-100">
							{$i18n.t('No results found')}
						</div>
					</div>
				{/each}
			</div>
		</slot>
	</Select.Content>
</Select.Root>
