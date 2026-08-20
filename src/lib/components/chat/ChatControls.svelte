<script lang="ts">
	import { Pane, PaneResizer, type PaneAPI } from 'paneforge';
	import { onMount, tick } from 'svelte';

	import { showControls, showArtifacts, showEmbeds } from '$lib/stores';

	import Drawer from '../common/Drawer.svelte';
	import Artifacts from './Artifacts.svelte';
	import Embeds from './ChatControls/Embeds.svelte';

	export let chatId: string | null = null;
	export let pane: PaneAPI | undefined = undefined;

	let largeScreen = false;
	let dragged = false;
	let minSize = 0;
	let paneReady = false;

	export const openPane = () => {
		if (!pane) return;
		const container = document.getElementById('chat-container');
		if (!container) return;

		const savedSize = parseInt(localStorage?.chatControlsSize);
		if (savedSize) {
			pane.resize(Math.floor((savedSize / container.clientWidth) * 100));
		} else {
			pane.resize(minSize);
		}
	};

	const handleMediaQuery = (event: MediaQueryListEvent | MediaQueryList) => {
		largeScreen = event.matches;
		if (!largeScreen) pane = undefined;
	};

	const onMouseDown = () => {
		dragged = true;
	};

	const onMouseUp = () => {
		dragged = false;
	};

	onMount(() => {
		const mediaQuery = window.matchMedia('(min-width: 1024px)');
		mediaQuery.addEventListener('change', handleMediaQuery);
		handleMediaQuery(mediaQuery);

		let resizeObserver: ResizeObserver | null = null;
		let destroyed = false;

		const init = async () => {
			await tick();
			if (destroyed) return;

			if ($showControls && pane) openPane();
			setTimeout(() => {
				if (!destroyed) paneReady = true;
			}, 0);

			const container = document.getElementById('chat-container');
			if (!container) return;
			minSize = Math.floor((350 / container.clientWidth) * 100);
			resizeObserver = new ResizeObserver((entries) => {
				for (const entry of entries) {
					minSize = Math.floor((350 / entry.contentRect.width) * 100);
					if (!$showControls || !pane) continue;
					if (pane.isExpanded() && pane.getSize() < minSize) {
						pane.resize(minSize);
						continue;
					}
					const savedSize = parseInt(localStorage?.chatControlsSize);
					const size = Math.floor((savedSize / container.clientWidth) * 100);
					if (size < minSize) pane.resize(minSize);
				}
			});
			resizeObserver.observe(container);
		};
		void init();

		document.addEventListener('mousedown', onMouseDown);
		document.addEventListener('mouseup', onMouseUp);

		return () => {
			destroyed = true;
			paneReady = false;
			resizeObserver?.disconnect();
			if (!largeScreen) showControls.set(false);
			mediaQuery.removeEventListener('change', handleMediaQuery);
			document.removeEventListener('mousedown', onMouseDown);
			document.removeEventListener('mouseup', onMouseUp);
		};
	});

	const closeHandler = () => {
		if (!largeScreen) showControls.set(false);
		showArtifacts.set(false);
		showEmbeds.set(false);
	};

	$: if (paneReady && !chatId) closeHandler();
	$: specialPanel = $showArtifacts || $showEmbeds;
</script>

{#if !largeScreen}
	{#if $showControls}
		<Drawer
			show={$showControls}
			onClose={() => showControls.set(false)}
			className="min-h-[100dvh] !bg-white dark:!bg-gray-850"
		>
			<div class="h-[100dvh] min-h-0">
				{#if $showEmbeds}
					<Embeds />
				{:else if $showArtifacts}
					<Artifacts />
				{/if}
			</div>
		</Drawer>
	{/if}
{:else}
	{#if $showControls}
		<PaneResizer
			class="relative flex items-center justify-center group border-l border-gray-50 dark:border-gray-850/30 hover:border-gray-200 dark:hover:border-gray-800 transition z-20"
			id="controls-resizer"
		>
			<div
				class="absolute -left-1.5 -right-1.5 -top-0 -bottom-0 z-20 cursor-col-resize bg-transparent"
			></div>
		</PaneResizer>
	{/if}

	<Pane
		bind:pane
		defaultSize={0}
		onResize={(size) => {
			if (!$showControls || !pane?.isExpanded()) return;
			if (size < minSize) {
				pane.resize(minSize);
				localStorage.chatControlsSize = 0;
				return;
			}
			const container = document.getElementById('chat-container');
			if (container) {
				localStorage.chatControlsSize = Math.floor((size / 100) * container.clientWidth);
			}
		}}
		onCollapse={() => {
			if (paneReady) showControls.set(false);
		}}
		collapsible={true}
		class="z-10 bg-white dark:bg-gray-850"
	>
		{#if $showControls}
			<div class="flex max-h-full min-h-full">
				<div
					class="w-full {specialPanel
						? ''
						: 'bg-white dark:shadow-lg dark:bg-gray-850'} z-40 pointer-events-auto scrollbar-hidden"
					id="controls-container"
				>
					{#if $showEmbeds}
						<Embeds overlay={dragged} />
					{:else if $showArtifacts}
						<Artifacts overlay={dragged} />
					{/if}
				</div>
			</div>
		{/if}
	</Pane>
{/if}
