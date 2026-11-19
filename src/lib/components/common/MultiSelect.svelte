<script lang="ts">
	import { createEventDispatcher, getContext, tick } from 'svelte';
	import type { Writable } from 'svelte/store';
	import type { i18n as I18n } from 'i18next';
	import { flyAndScale } from '$lib/utils/transitions';

	import Check from '$lib/components/icons/Check.svelte';
	import ChevronDown from '$lib/components/icons/ChevronDown.svelte';
	import Search from '$lib/components/icons/Search.svelte';

	const dispatch = createEventDispatcher();
	const i18n = getContext<Writable<I18n>>('i18n');

	export let value: string[] = [];
	export let options: ({ label?: string; value: string; count?: number } | string)[] = [];
	export let placeholder = '';
	export let className = '';
	export let contentClassName = '';
	export let searchEnabled = false;
	export let searchPlaceholder = '';
	export let clearable = false;
	export let ariaLabel = '';
	export let summary = '';
	export let disabled = false;
	export let controlled = false;

	let open = false;
	let triggerEl: HTMLButtonElement;
	let contentEl: HTMLDivElement;
	let searchEl: HTMLInputElement;
	let search = '';

	$: items = options.map((option): { value: string; label: string; count?: number } =>
		typeof option === 'string'
			? { value: option, label: option }
			: { value: option.value, label: option.label ?? option.value, count: option.count }
	);
	$: filteredItems = items.filter((item) => item.label.toLocaleLowerCase().includes(search.trim().toLocaleLowerCase()));
	$: selectedValues = Array.isArray(value) ? value : [];
	$: selectedLabels = items
		.filter((item) => selectedValues.includes(item.value))
		.map((item) => item.label);

	const toggleItem = (itemValue: string) => {
		const current = Array.isArray(value) ? value : [];
		change(current.includes(itemValue)
			? current.filter((currentValue) => currentValue !== itemValue)
			: [...current, itemValue]);
	};
	function change(next: string[]) {
		if (disabled) return;
		if (!controlled) value = next;
		dispatch('change', next);
	}

	function portal(node: HTMLElement) {
		const target = triggerEl?.closest('.modal')?.firstElementChild ?? document.body;
		target.appendChild(node);
		return {
			destroy() {
				node.parentNode?.removeChild(node);
			}
		};
	}

	// The menu lives inside the modal, whose content box can be a transformed containing block for
	// fixed elements; measure that box so the menu still lands under the trigger.
	function containingBlock() {
		const probe = document.createElement('div');
		probe.style.cssText = 'position:fixed;inset:0;visibility:hidden;pointer-events:none';
		contentEl.parentElement!.appendChild(probe);
		const box = probe.getBoundingClientRect();
		probe.remove();
		return box;
	}

	let placed = '';
	function positionContent() {
		if (!triggerEl || !contentEl) return;
		const rect = triggerEl.getBoundingClientRect();
		const key = `${rect.left},${rect.top},${rect.width},${rect.height},${window.innerWidth},${window.innerHeight}`;
		if (key === placed) return;
		placed = key;
		const box = containingBlock();
		const width = Math.min(Math.max(rect.width, searchEnabled ? 260 : 170), window.innerWidth - 16);
		const below = window.innerHeight - rect.bottom - 12;
		const above = rect.top - 12;
		const upward = below < 240 && above > below;

		contentEl.style.position = 'fixed';
		contentEl.style.zIndex = '9999';
		contentEl.style.top = upward ? 'auto' : `${rect.bottom + 4 - box.top}px`;
		contentEl.style.bottom = upward ? `${box.bottom - rect.top + 4}px` : 'auto';
		contentEl.style.left = `${Math.max(8, Math.min(rect.left, window.innerWidth - width - 8)) - box.left}px`;
		contentEl.style.width = `${width}px`;
		contentEl.style.maxHeight = `${Math.max(100, Math.min(360, upward ? above : below))}px`;
	}

	// Follow the trigger while open: page or modal scroll, window resize, and the filter bar wrapping.
	function follow(_node: HTMLElement) {
		let frame = requestAnimationFrame(function step() {
			positionContent();
			frame = requestAnimationFrame(step);
		});
		return { destroy() { cancelAnimationFrame(frame); placed = ''; } };
	}

	async function toggleOpen() {
		if (disabled) return;
		open = !open;
		if (open) {
			search = '';
			await tick();
			positionContent();
			if (searchEnabled) searchEl?.focus();
			else contentEl?.querySelector<HTMLButtonElement>('[role="option"]')?.focus();
		}
	}

	function handleWindowClick(event: MouseEvent) {
		if (!open || !(event.target instanceof Node) || triggerEl?.contains(event.target) || contentEl?.contains(event.target)) return;
		open = false;
	}

	function handleKeydown(event: KeyboardEvent) {
		if (event.key === 'Escape' && open) {
			open = false;
			triggerEl?.focus();
		}
	}
	function handleFocus(event: FocusEvent) {
		if (open && event.target instanceof Node && !triggerEl?.contains(event.target) && !contentEl?.contains(event.target)) open = false;
	}
	function moveFocus(event: KeyboardEvent) {
		if (!['ArrowDown', 'ArrowUp', 'Home', 'End'].includes(event.key)) return;
		const buttons = [...contentEl.querySelectorAll<HTMLButtonElement>('[role="option"]')];
		if (!buttons.length) return;
		const index = buttons.indexOf(document.activeElement as HTMLButtonElement);
		const next = event.key === 'Home' ? 0 : event.key === 'End' ? buttons.length - 1
			: (index + (event.key === 'ArrowUp' ? -1 : 1) + buttons.length) % buttons.length;
		event.preventDefault(); buttons[next].focus();
	}
</script>

<svelte:window
	on:click={handleWindowClick}
	on:keydown={handleKeydown}
	on:focusin={handleFocus}
/>

<button
	bind:this={triggerEl}
	class={className}
	aria-label={ariaLabel || placeholder}
	aria-expanded={open}
	aria-haspopup="listbox"
	type="button"
	{disabled}
	on:click={toggleOpen}
>
	<div class="flex w-full items-center justify-between gap-2">
		<span class="truncate text-left {selectedLabels.length ? '' : 'text-gray-500'}">
			{summary || (selectedLabels.length ? selectedLabels.join(', ') : placeholder)}
		</span>
		<ChevronDown className="size-3 shrink-0" strokeWidth="2.5" />
	</div>
</button>

{#if open}
	<div use:portal use:follow bind:this={contentEl} transition:flyAndScale class="flex flex-col overflow-hidden rounded-xl border border-gray-100 bg-white shadow-lg dark:border-gray-800 dark:bg-gray-850 dark:text-white {contentClassName}">
		{#if searchEnabled}
			<div class="flex shrink-0 items-center gap-2 border-b border-gray-100 px-3 py-2 dark:border-gray-800"><Search className="size-3.5 shrink-0 text-gray-400" /><input bind:this={searchEl} bind:value={search} {disabled} class="min-w-0 flex-1 bg-transparent py-1 text-sm outline-none" placeholder={searchPlaceholder} aria-label={searchPlaceholder} on:keydown={(event) => { if (event.key === 'ArrowDown' || event.key === 'ArrowUp') moveFocus(event); }} /></div>
		{/if}
		{#if clearable && selectedValues.length}
			<div class="flex shrink-0 items-center justify-between gap-2 px-3 py-2 text-xs text-gray-500"><span>{$i18n.t('{{count}} selected', { count: selectedValues.length })}</span><button type="button" {disabled} class="rounded-md px-1.5 py-1 text-gray-600 hover:bg-gray-100 dark:text-gray-300 dark:hover:bg-gray-800" on:click={() => change([])}>{$i18n.t('Clear all')}</button></div>
		{/if}
		<div
			class="min-h-0 overflow-y-auto overscroll-contain p-1"
			role="listbox"
			tabindex="-1"
			aria-label={ariaLabel || placeholder}
			aria-multiselectable="true"
			on:keydown={moveFocus}
		>
			{#each filteredItems as item (item.value)}
				<button
					class="flex w-full cursor-pointer items-center gap-2 rounded-md px-3 py-1.5 text-sm hover:bg-gray-50 focus-visible:bg-gray-100 focus-visible:outline-none dark:hover:bg-gray-800 dark:focus-visible:bg-gray-800"
					type="button"
					{disabled}
					role="option"
					aria-selected={selectedValues.includes(item.value)}
					on:click={() => toggleItem(item.value)}
				>
					<span
						class="flex size-3.5 shrink-0 items-center justify-center rounded-sm outline -outline-offset-1 outline-[1.5px] {selectedValues.includes(
							item.value
						)
							? 'bg-black text-white outline-black dark:bg-white dark:text-black dark:outline-white'
							: 'outline-gray-200 dark:outline-gray-600'}"
					>
						{#if selectedValues.includes(item.value)}
							<Check className="size-3" strokeWidth="3" />
						{/if}
					</span>
					<span
						title={item.label}
						class="min-w-0 flex-1 truncate text-left {selectedValues.includes(item.value)
							? ''
							: 'text-gray-500 dark:text-gray-400'}"
					>
						{item.label}
					</span>
					{#if item.count !== undefined}<span class="shrink-0 text-xs tabular-nums text-gray-400">{item.count}</span>{/if}
				</button>
			{:else}<p class="px-3 py-3 text-xs text-gray-500">{$i18n.t('No results found')}</p>
			{/each}
		</div>
	</div>
{/if}
