<script lang="ts" context="module">
	import type { Writable } from 'svelte/store';
	export const librarySidebarContext = Symbol('library-sidebar');
	export type LibrarySidebarState = {
		compact: Writable<boolean>;
		desktopOpen: Writable<boolean>;
		compactOpen: Writable<boolean>;
		width: Writable<number>;
		maxWidth: Writable<number>;
	};
	export const librarySidebarDefaultWidth = 224;
	export const librarySidebarMinWidth = 180;
	export const librarySidebarWidthKey = 'libraryFolderWidth';
</script>

<script lang="ts">
	import { getContext } from 'svelte';
	import type { i18n as I18n } from 'i18next';
	import XMark from '$lib/components/icons/XMark.svelte';
	import PanelResizeHandle from '$lib/components/common/PanelResizeHandle.svelte';

	export let id: string;
	export let active = true;
	const i18n = getContext<Writable<I18n>>('i18n');
	const { compact, desktopOpen, compactOpen, width, maxWidth } = getContext<LibrarySidebarState>(librarySidebarContext);
	let drawer: HTMLDialogElement;
	$: displayedWidth = Math.min($width, $maxWidth);

	$: if (drawer) {
		if (active && $compactOpen) {
			if (!drawer.open) drawer.showModal();
		} else if (drawer.open) drawer.close();
	}
</script>

{#if $compact}
	<dialog {id} bind:this={drawer} aria-label={$i18n.t('Library sidebar')}
		class="fixed inset-y-0 left-0 right-auto m-0 h-dvh max-h-dvh w-[min(18rem,85vw)] max-w-none overflow-hidden border-0 bg-white p-0 text-gray-900 backdrop:bg-black/30 dark:bg-gray-900 dark:text-gray-100 dark:backdrop:bg-black/60"
		on:cancel|preventDefault={() => compactOpen.set(false)}
		on:pointerdown={(event) => { if (event.target === drawer) compactOpen.set(false); }}>
		<div class="flex h-full min-h-0 flex-col">
			<div class="flex shrink-0 justify-end px-2 pt-2">
				<button type="button" class="rounded-lg p-2 hover:bg-gray-100 dark:hover:bg-gray-850" aria-label={$i18n.t('Close library sidebar')} on:click={() => compactOpen.set(false)}>
					<XMark className="size-4" />
				</button>
			</div>
			<div class="min-h-0 flex-1"><slot /></div>
		</div>
	</dialog>
{:else}
	<div {id} hidden={!active || !$desktopOpen} class="relative h-full shrink-0 border-r border-gray-100 dark:border-gray-850" style:width={`${displayedWidth}px`}>
		<slot />
		{#if active && $desktopOpen}
			<div class="absolute inset-y-0 right-0">
				<PanelResizeHandle value={displayedWidth} min={librarySidebarMinWidth} max={$maxWidth} defaultValue={librarySidebarDefaultWidth}
					label={$i18n.t('Resize sidebar')} onResize={width.set}
					onCommit={(value) => localStorage.setItem(librarySidebarWidthKey, String(value))} />
			</div>
		{/if}
	</div>
{/if}
