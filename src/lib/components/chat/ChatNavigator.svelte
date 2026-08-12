<script lang="ts">
	import type { i18n as i18nType } from 'i18next';
	import { getContext, onDestroy, tick } from 'svelte';
	import type { Writable } from 'svelte/store';
	import { removeFormattings } from '$lib/utils';

	const i18n: Writable<i18nType> = getContext('i18n');

	type ChatMessage = {
		id: string;
		role?: string;
		content?: unknown;
		model?: string;
		modelName?: string;
		done?: boolean;
		error?: unknown;
	};

	type TurnItem = {
		id: string;
		message: ChatMessage;
		userMessage?: ChatMessage;
		assistantMessages: ChatMessage[];
		index: number;
		renderIndex: number;
		startIndex: number;
		endIndex: number;
		position: number;
	};

	export let messages: ChatMessage[] = [];
	export let container: HTMLDivElement | undefined;
	export let onNavigate: (messageId: string) => void = () => {};

	// The ruler fills its band at this many turns; longer chats are downsampled so
	// it can never overflow. Spacing is fixed off this count, so 2…MAX_TICKS turns
	// all share the same tick-to-tick distance.
	const MAX_TICKS = 50;
	// Hover magnifier: the focused tick reaches this length multiple, and each step
	// away drops one step (5 → 4 → 3 → 2 → 1 → 1 …) on both sides.
	const HOVER_PEAK = 5;
	const MIN_VISIBLE_MESSAGES = 2;
	const MESSAGE_ID_PREFIX = 'message-';

	let trackElement: HTMLDivElement | null = null;
	let activeMessageId = '';
	let hoveredItem: TurnItem | null = null;
	let dragging = false;
	let scrollContainer: HTMLDivElement | undefined;
	let resizeObserver: ResizeObserver | null = null;
	// Tracks which turn is at the reading line WITHOUT polling layout on scroll.
	let messageObserver: IntersectionObserver | null = null;
	let bandElements = new Set<HTMLElement>();
	let messageIndex = new Map<string, number>();
	let observeRAF: number | null = null;
	let observeSignature = '';
	let observerSettleTimer: ReturnType<typeof setTimeout> | null = null;
	let scrubRAF: number | null = null;
	let pendingScrubMessageId = '';
	let lastScrubIndex = -1;
	// Heights fed by ResizeObserver.contentRect (never read synchronously). The
	// rail's vertical layout derives from these, so tick spacing recomputes with
	// zero DOM reads — only a resize re-measures.
	let viewportHeight = 0;
	let frameHeight = 0;
	let navigatorStyle = 'top: 22px; bottom: 26px; left: 12px;';
	let trackStyle = 'top: 50%; height: 0px;';

	$: cleanMessages = (messages ?? []).filter((message) => message?.id);
	$: turns = buildTurns(cleanMessages);
	$: messageIndex = buildMessageIndex(cleanMessages);
	$: activeMessageIndex = messageIndex.get(activeMessageId) ?? -1;
	$: activeTurn =
		activeMessageIndex >= 0
			? turns.find((turn) => activeMessageIndex >= turn.startIndex && activeMessageIndex <= turn.endIndex)
			: null;
	$: navItems = sampleTurns(turns);
	$: bindScrollContainer(container);
	// Re-observe only when the SET of messages changes (not on every streamed
	// token), and recompute tick spacing from the cached height (no layout read).
	$: scheduleObserve(observeKey(cleanMessages));
	$: (navItems, frameHeight, updateTrackStyle());

	const clamp = (value: number, min: number, max: number) => Math.min(max, Math.max(min, value));

	function buildTurns(items: ChatMessage[]): TurnItem[] {
		const grouped: Omit<TurnItem, 'renderIndex' | 'position'>[] = [];
		let current: Omit<TurnItem, 'renderIndex' | 'position'> | null = null;

		for (const [index, message] of items.entries()) {
			if (message.role === 'user' || !current) {
				current = {
					id: message.id,
					message,
					userMessage: message.role === 'user' ? message : undefined,
					assistantMessages: message.role === 'assistant' ? [message] : [],
					index: grouped.length,
					startIndex: index,
					endIndex: index
				};
				grouped.push(current);
				continue;
			}

			current.assistantMessages.push(message);
			current.endIndex = index;
		}

		return grouped.map((turn, renderIndex) => ({
			...turn,
			renderIndex,
			position: grouped.length > 1 ? renderIndex / (grouped.length - 1) : 0.5
		}));
	}

	function sampleTurns(items: TurnItem[]): TurnItem[] {
		if (items.length <= MAX_TICKS) {
			return items.map((item, renderIndex) => ({
				...item,
				renderIndex,
				position: items.length > 1 ? renderIndex / (items.length - 1) : 0.5
			}));
		}

		const stride = Math.ceil(items.length / MAX_TICKS);
		const sampledMap = new Map<string, TurnItem>();
		for (let index = 0; index < items.length; index += stride) {
			sampledMap.set(items[index].id, items[index]);
		}

		sampledMap.set(items[0].id, items[0]);
		if (activeTurn) {
			sampledMap.set(activeTurn.id, activeTurn);
		}
		sampledMap.set(items.at(-1)!.id, items.at(-1)!);

		const sampled = Array.from(sampledMap.values())
			.sort((a, b) => a.index - b.index)
			.slice(0, MAX_TICKS);

		return sampled.map((item, renderIndex) => ({
			...item,
			renderIndex,
			position: sampled.length > 1 ? renderIndex / (sampled.length - 1) : 0.5
		}));
	}

	// Length multiplier for a tick. At rest every tick is 1×; only the hovered tick
	// and its near neighbours grow — a discrete tent that steps down by one each
	// tick away from the cursor and floors at 1× (HOVER_PEAK → … → 1 → 1 …).
	// `hovered` is passed in (not read from the closure) so Svelte tracks it as a
	// dependency of the inline style and actually re-runs this on hover.
	function tickScale(item: TurnItem, hovered: TurnItem | null): number {
		if (!hovered) {
			return 1;
		}
		const distance = Math.abs(item.renderIndex - hovered.renderIndex);
		return Math.max(1, HOVER_PEAK - distance);
	}

	// Which tick is black: the hovered one while hovering, otherwise the turn at
	// the current scroll position. Both refs are taken as arguments so the markup
	// expression re-evaluates when either changes.
	function isCurrentTick(
		item: TurnItem,
		hovered: TurnItem | null,
		active: TurnItem | null | undefined
	): boolean {
		return hovered ? hovered.id === item.id : active?.id === item.id;
	}

	function buildMessageIndex(items: ChatMessage[]): Map<string, number> {
		const map = new Map<string, number>();
		items.forEach((message, index) => map.set(message.id, index));
		return map;
	}

	function currentInsets() {
		const isMobile =
			typeof window !== 'undefined' && window.matchMedia('(max-width: 767px)').matches;
		return {
			top: isMobile ? 14 : 22,
			bottom: isMobile ? 18 : 26,
			left: isMobile ? 4 : 12
		};
	}

	// The rail is CSS-positioned (absolute, hugging the pane's left edge) so it
	// follows the sidebar with NO JavaScript — these are just the static insets,
	// recomputed only when the mobile/desktop breakpoint flips. No layout read.
	function updateInsets() {
		const { top, bottom, left } = currentInsets();
		navigatorStyle = `top: ${top}px; bottom: ${bottom}px; left: ${left}px;`;
	}

	function bindScrollContainer(nextContainer: HTMLDivElement | undefined) {
		if (scrollContainer === nextContainer) {
			return;
		}

		resizeObserver?.disconnect();
		messageObserver?.disconnect();
		bandElements = new Set();

		scrollContainer = nextContainer;
		updateInsets();

		if (scrollContainer) {
			// ResizeObserver hands us the pane's height in `contentRect` — measured by
			// the browser off the critical path — so we never call getBoundingClientRect
			// or clientHeight, which would force a full reflow of the message tree on
			// every sidebar-drag frame (the old source of the stutter).
			if (typeof ResizeObserver !== 'undefined') {
				resizeObserver = new ResizeObserver(handleResize);
				resizeObserver.observe(scrollContainer);
			}
			rebuildMessageObserver();
		}
	}

	function handleResize(entries: ResizeObserverEntry[]) {
		const entry = entries[entries.length - 1];
		viewportHeight = entry.contentRect.height;
		const { top, bottom } = currentInsets();
		frameHeight = Math.max(96, viewportHeight - top - bottom);
		updateTrackStyle();

		// The reading-line band depends on height; rebuild it once the drag settles
		// rather than every frame.
		if (observerSettleTimer !== null) {
			clearTimeout(observerSettleTimer);
		}
		observerSettleTimer = setTimeout(() => {
			observerSettleTimer = null;
			rebuildMessageObserver();
		}, 150);
	}

	// Pure arithmetic off the cached height + tick count — no DOM access, so it is
	// safe to run on every navItems change without touching layout.
	function updateTrackStyle() {
		// At MAX_TICKS the ruler fills the middle 20%–80% band of the usable height
		// — never the whole page. Spacing is fixed off that band, so fewer turns
		// make a smaller centred cluster with the same tick spacing.
		const band = frameHeight * 0.6;
		const period = band / (MAX_TICKS - 1);
		const count = navItems.length;
		const trackHeight = count > 1 ? (count - 1) * period : 0;
		trackStyle = [
			`top: ${(frameHeight - trackHeight) / 2}px`,
			`height: ${trackHeight}px`
		].join('; ');
	}

	// Active-turn tracking via IntersectionObserver: the browser tells us when a
	// message crosses the reading line, off the main layout path. No getBoundingClientRect,
	// no scanning — scrolling a 1000-message chat costs us nothing per frame.
	function rebuildMessageObserver() {
		if (!scrollContainer || typeof IntersectionObserver === 'undefined') {
			return;
		}
		messageObserver?.disconnect();
		bandElements = new Set();

		// Use the height the ResizeObserver already gave us (no clientHeight read).
		const h = viewportHeight || 600;
		const line = Math.min(160, h * 0.28);
		const top = Math.round(line);
		const bottom = Math.max(0, Math.round(h - line - 16));

		messageObserver = new IntersectionObserver(onMessageIntersect, {
			root: scrollContainer,
			// Shrink the root to a thin band at the reading line; a message is
			// "intersecting" only while it sits on that line.
			rootMargin: `-${top}px 0px -${bottom}px 0px`,
			threshold: 0
		});
		observeMessages();
	}

	function observeMessages() {
		if (!scrollContainer || !messageObserver) {
			return;
		}
		for (const element of scrollContainer.querySelectorAll<HTMLElement>(
			`[id^="${MESSAGE_ID_PREFIX}"]`
		)) {
			messageObserver.observe(element);
		}
	}

	// Cheap signature of the message set: changes when a message is added/removed
	// or the chat is switched, but NOT while a reply streams in (same first/last
	// id and count), so streaming never triggers a re-scan.
	function observeKey(items: ChatMessage[]): string {
		return items.length
			? `${items.length}:${items[0].id}:${items[items.length - 1].id}`
			: '0';
	}

	// Re-observe after the message set changes. rAF-deferred so the new elements
	// exist in the DOM. observe() on an already-observed element is a no-op.
	function scheduleObserve(key: string) {
		if (key === observeSignature) {
			return;
		}
		observeSignature = key;
		if (!messageObserver || observeRAF !== null) {
			return;
		}
		observeRAF = requestAnimationFrame(() => {
			observeRAF = null;
			observeMessages();
		});
	}

	function onMessageIntersect(entries: IntersectionObserverEntry[]) {
		for (const entry of entries) {
			const element = entry.target as HTMLElement;
			if (entry.isIntersecting) {
				bandElements.add(element);
			} else {
				bandElements.delete(element);
			}
		}

		// The active turn is the topmost message currently on the reading line.
		let bestId = '';
		let bestIndex = Number.POSITIVE_INFINITY;
		for (const element of bandElements) {
			if (!element.isConnected) {
				bandElements.delete(element);
				continue;
			}
			const id = element.id.slice(MESSAGE_ID_PREFIX.length);
			const index = messageIndex.get(id) ?? Number.POSITIVE_INFINITY;
			if (index < bestIndex) {
				bestIndex = index;
				bestId = id;
			}
		}

		if (bestId) {
			activeMessageId = bestId;
		} else if (!activeMessageId && cleanMessages.length > 0) {
			activeMessageId = cleanMessages.at(-1)?.id ?? '';
		}
	}

	function contentToText(content: unknown): string {
		if (typeof content === 'string') {
			return content;
		}

		if (Array.isArray(content)) {
			return content
				.map((part) => {
					if (typeof part === 'string') {
						return part;
					}
					if (part && typeof part === 'object' && 'text' in part) {
						return String((part as { text?: unknown }).text ?? '');
					}
					return '';
				})
				.join(' ');
		}

		return '';
	}

	function previewText(message: ChatMessage | undefined, maxLength = 120): string {
		if (!message) {
			return '';
		}

		const text = removeFormattings(
			contentToText(message.content).replace(/<details[^>]*>[\s\S]*?(?:<\/details>|$)/gi, ' ')
		)
			.replace(/<[^>]+>/g, ' ')
			.replace(/\s+/g, ' ')
			.trim();
		if (text) {
			return text.length > maxLength ? `${text.slice(0, maxLength)}...` : text;
		}
		if (message.error) {
			return $i18n.t('Error');
		}
		if (message.role === 'assistant' && !message.done) {
			return $i18n.t('Generating...');
		}
		return $i18n.t('Empty message');
	}

	function turnTitle(item: TurnItem): string {
		return previewText(item.userMessage ?? item.message, 56);
	}

	function turnBody(item: TurnItem): string {
		return previewText(item.assistantMessages.at(-1) ?? item.message, 126);
	}

	function turnHasAssistant(item: TurnItem): boolean {
		return item.assistantMessages.length > 0;
	}

	function scrollMessageIntoView(messageId: string, behavior: ScrollBehavior) {
		const element = document.getElementById(`${MESSAGE_ID_PREFIX}${messageId}`);
		if (!element) {
			return false;
		}

		element.scrollIntoView({ behavior, block: 'start' });
		activeMessageId = messageId;
		return true;
	}

	async function navigateToTurn(item: TurnItem, behavior: ScrollBehavior = 'smooth') {
		const messageId = item.userMessage?.id ?? item.message.id;
		onNavigate(messageId);
		await tick();

		// scrollMessageIntoView sets the active id directly; the IntersectionObserver
		// refines it as the target settles on the reading line.
		if (!scrollMessageIntoView(messageId, behavior)) {
			requestAnimationFrame(() => scrollMessageIntoView(messageId, behavior));
		}
	}

	function itemFromPointer(clientY: number): TurnItem | null {
		if (!trackElement || navItems.length === 0) {
			return null;
		}

		if (navItems.length === 1) {
			return navItems[0];
		}

		const rect = trackElement.getBoundingClientRect();
		const ratio = rect.height > 0 ? clamp((clientY - rect.top) / rect.height, 0, 1) : 0.5;
		const index = Math.round(ratio * (navItems.length - 1));
		return navItems[index] ?? null;
	}

	function hoverToPointer(clientY: number) {
		const item = itemFromPointer(clientY);
		if (item) {
			hoveredItem = item;
		}
	}

	function scrubToPointer(clientY: number) {
		const item = itemFromPointer(clientY);
		if (!item || item.index === lastScrubIndex) {
			return;
		}

		lastScrubIndex = item.index;
		hoveredItem = item;
		pendingScrubMessageId = item.userMessage?.id ?? item.message.id;

		if (scrubRAF !== null) {
			return;
		}

		scrubRAF = requestAnimationFrame(() => {
			scrubRAF = null;
			const messageId = pendingScrubMessageId;
			const target = navItems.find((item) => (item.userMessage?.id ?? item.message.id) === messageId);
			if (target) {
				void navigateToTurn(target, 'auto');
			}
		});
	}

	function handlePointerDown(event: PointerEvent) {
		if (!trackElement) {
			return;
		}

		event.preventDefault();
		dragging = true;
		lastScrubIndex = -1;
		trackElement.setPointerCapture?.(event.pointerId);
		scrubToPointer(event.clientY);
	}

	function handlePointerMove(event: PointerEvent) {
		if (dragging) {
			scrubToPointer(event.clientY);
			return;
		}
		hoverToPointer(event.clientY);
	}

	function handlePointerUp(event: PointerEvent) {
		dragging = false;
		lastScrubIndex = -1;
		trackElement?.releasePointerCapture?.(event.pointerId);
	}

	onDestroy(() => {
		resizeObserver?.disconnect();
		messageObserver?.disconnect();
		if (observeRAF !== null) {
			cancelAnimationFrame(observeRAF);
		}
		if (observerSettleTimer !== null) {
			clearTimeout(observerSettleTimer);
		}
		if (scrubRAF !== null) {
			cancelAnimationFrame(scrubRAF);
		}
	});
</script>

<!-- Only insets change here (breakpoint flip); size is handled by ResizeObserver. -->
<svelte:window on:resize={updateInsets} />

{#if cleanMessages.length >= MIN_VISIBLE_MESSAGES && navItems.length > 0}
	<nav
		class="chat-navigator pointer-events-none absolute z-40 flex w-9 items-stretch justify-center"
		style={navigatorStyle}
		aria-label={$i18n.t('Conversation navigator')}
	>
		<div class="relative h-full w-full">
			<div
				bind:this={trackElement}
				class="pointer-events-auto absolute left-1/2 w-8 -translate-x-1/2 touch-none"
				style={trackStyle}
				role="slider"
				aria-valuemin="1"
				aria-valuemax={turns.length}
				aria-valuenow={activeTurn ? activeTurn.index + 1 : 1}
				tabindex="-1"
				on:pointerdown={handlePointerDown}
				on:pointermove={handlePointerMove}
				on:pointerup={handlePointerUp}
				on:pointercancel={handlePointerUp}
				on:mouseleave={() => {
					if (!dragging) hoveredItem = null;
				}}
			>
				{#each navItems as item (item.id)}
					<button
						type="button"
						class="turn-button"
						class:tick-current={isCurrentTick(item, hoveredItem, activeTurn)}
						style="top: {item.position * 100}%; --scale: {tickScale(item, hoveredItem)};"
						aria-label={$i18n.t('Jump to turn {{turn}}', { turn: item.index + 1 })}
						on:pointerdown|stopPropagation={() => {
							hoveredItem = item;
						}}
						on:mouseenter={() => {
							hoveredItem = item;
						}}
						on:focus={() => {
							hoveredItem = item;
						}}
						on:blur={() => {
							hoveredItem = null;
						}}
						on:click={() => navigateToTurn(item)}
					>
						<span
							class="turn-bar"
							class:pending={!turnHasAssistant(item)}
							aria-hidden="true"
						></span>
					</button>
				{/each}

				{#if hoveredItem}
					<div
						class="navigator-preview pointer-events-none absolute left-9 w-80 max-w-[calc(100vw-4.25rem)] -translate-y-1/2 text-left"
						style="top: {hoveredItem.position * 100}%"
					>
						<div class="preview-card">
							<div class="preview-title">{turnTitle(hoveredItem)}</div>
							<div class="preview-body">{turnBody(hoveredItem)}</div>
						</div>
					</div>
				{/if}
			</div>
		</div>
	</nav>
{/if}

<style>
	.turn-button {
		/* --scale is the length multiplier (1 at rest, up to HOVER_PEAK on hover). */
		--scale: 1;
		/* Resting (1×) tick length; hover scales it up to HOVER_PEAK×. */
		--unit: 6.5px;
		position: absolute;
		left: 50%;
		display: flex;
		min-height: 11px;
		width: 2rem;
		transform: translate(-50%, -50%);
		align-items: center;
		justify-content: flex-start;
		padding-left: 2px;
		border-radius: 9999px;
	}

	.turn-bar {
		display: block;
		/* One bar per full turn (your prompt + the model reply). Only the LENGTH
		   responds to hover, via the discrete --scale tent; thickness is constant. */
		width: calc(var(--scale) * var(--unit));
		height: 2px;
		border-radius: 9999px;
		background: rgba(166, 166, 172, 0.82);
		transition:
			width 200ms cubic-bezier(0.22, 0.61, 0.36, 1),
			background-color 200ms ease,
			box-shadow 200ms ease;
	}

	.turn-bar.pending {
		opacity: 0.5;
	}

	/* Only the tick under the cursor (or, at rest, the current scroll position)
	   goes black; every other tick keeps the default colour. */
	.tick-current .turn-bar {
		background: rgba(10, 10, 12, 0.96);
		box-shadow: 0 0.5px 1.5px rgba(0, 0, 0, 0.16);
	}

	.preview-card {
		border: 1px solid rgba(210, 210, 215, 0.72);
		border-radius: 10px;
		background: rgba(255, 255, 255, 0.82);
		box-shadow:
			0 18px 40px rgba(0, 0, 0, 0.12),
			0 2px 8px rgba(0, 0, 0, 0.06);
		padding: 11px 13px 12px;
		backdrop-filter: blur(20px) saturate(1.45);
		-webkit-backdrop-filter: blur(20px) saturate(1.45);
	}

	.preview-title {
		overflow: hidden;
		text-overflow: ellipsis;
		white-space: nowrap;
		color: rgba(28, 28, 30, 0.96);
		font-size: 0.875rem;
		font-weight: 650;
		line-height: 1.35rem;
	}

	.preview-body {
		display: -webkit-box;
		margin-top: 4px;
		-webkit-box-orient: vertical;
		-webkit-line-clamp: 3;
		overflow: hidden;
		color: rgba(99, 99, 102, 0.88);
		font-size: 0.75rem;
		line-height: 1.125rem;
	}

	:global(.dark) .turn-bar {
		background: rgba(142, 142, 147, 0.74);
	}

	:global(.dark) .tick-current .turn-bar {
		background: rgba(245, 245, 247, 0.95);
	}

	:global(.dark) .preview-card {
		border-color: rgba(88, 88, 92, 0.7);
		background: rgba(28, 28, 30, 0.78);
		box-shadow:
			0 18px 40px rgba(0, 0, 0, 0.35),
			0 2px 8px rgba(0, 0, 0, 0.2);
	}

	:global(.dark) .preview-title {
		color: rgba(245, 245, 247, 0.96);
	}

	:global(.dark) .preview-body {
		color: rgba(209, 209, 214, 0.82);
	}

	@media (max-width: 767px) {
		.chat-navigator {
			width: 1.5rem;
		}

		.turn-button {
			width: 1.5rem;
		}

		.navigator-preview {
			display: none;
		}
	}

	@media (pointer: coarse) {
		.navigator-preview {
			display: none;
		}
	}
</style>
