<script lang="ts">
	import { createEventDispatcher, tick } from 'svelte';
	import { flyAndScale } from '$lib/utils/transitions';

	import Check from '$lib/components/icons/Check.svelte';
	import ChevronDown from '$lib/components/icons/ChevronDown.svelte';

	const dispatch = createEventDispatcher();

	export let value: string[] = [];
	export let options: ({ label?: string; value: string } | string)[] = [];
	export let placeholder = '';
	export let className = '';

	let open = false;
	let triggerEl;
	let contentEl;

	$: items = options.map((option): { value: string; label: string } =>
		typeof option === 'string'
			? { value: option, label: option }
			: { value: option.value, label: option.label ?? option.value }
	);
	$: selectedValues = Array.isArray(value) ? value : [];
	$: selectedLabels = items
		.filter((item) => selectedValues.includes(item.value))
		.map((item) => item.label);

	const toggleItem = (itemValue) => {
		const current = Array.isArray(value) ? value : [];
		value = current.includes(itemValue)
			? current.filter((currentValue) => currentValue !== itemValue)
			: [...current, itemValue];
		dispatch('change');
	};

	function portal(node) {
		document.body.appendChild(node);
		return {
			destroy() {
				node.parentNode?.removeChild(node);
			}
		};
	}

	function positionContent() {
		if (!triggerEl || !contentEl) return;
		const rect = triggerEl.getBoundingClientRect();

		contentEl.style.position = 'fixed';
		contentEl.style.zIndex = '9999';
		contentEl.style.top = `${rect.bottom + 4}px`;
		contentEl.style.left = `${rect.left}px`;
		contentEl.style.minWidth = `${rect.width}px`;
		contentEl.style.width = `${rect.width}px`;
	}

	async function toggleOpen() {
		open = !open;
		if (open) {
			await tick();
			positionContent();
		}
	}

	function handleWindowClick(event) {
		if (!open || triggerEl?.contains(event.target) || contentEl?.contains(event.target)) return;
		open = false;
	}

	function handleKeydown(event) {
		if (event.key === 'Escape' && open) {
			open = false;
			triggerEl?.focus();
		}
	}
</script>

<svelte:window
	on:click={handleWindowClick}
	on:keydown={handleKeydown}
	on:scroll|capture={positionContent}
	on:resize={positionContent}
/>

<button
	bind:this={triggerEl}
	class={className}
	aria-label={placeholder}
	aria-expanded={open}
	aria-haspopup="listbox"
	type="button"
	on:click={toggleOpen}
>
	<div class="flex w-full items-center justify-between gap-2">
		<span class="truncate text-left {selectedLabels.length ? '' : 'text-gray-500'}">
			{selectedLabels.length ? selectedLabels.join(', ') : placeholder}
		</span>
		<ChevronDown className="size-3 shrink-0" strokeWidth="2.5" />
	</div>
</button>

{#if open}
	<div use:portal bind:this={contentEl} transition:flyAndScale>
		<div
			class="min-w-[170px] max-h-72 overflow-y-auto rounded-lg border border-gray-100 bg-white p-1 shadow-lg dark:border-gray-800 dark:bg-gray-850 dark:text-white"
			role="listbox"
			aria-multiselectable="true"
		>
			{#each items as item}
				<button
					class="flex w-full cursor-pointer items-center gap-2 rounded-md px-3 py-1.5 text-sm hover:bg-gray-50 dark:hover:bg-gray-800"
					type="button"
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
						class="truncate {selectedValues.includes(item.value)
							? ''
							: 'text-gray-500 dark:text-gray-400'}"
					>
						{item.label}
					</span>
				</button>
			{/each}
		</div>
	</div>
{/if}
