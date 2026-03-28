<script lang="ts">
	import { getContext, onDestroy, onMount, tick } from 'svelte';

	import Tooltip from '$lib/components/common/Tooltip.svelte';
	import ArrowUturnLeft from '$lib/components/icons/ArrowUturnLeft.svelte';
	import ArrowUturnRight from '$lib/components/icons/ArrowUturnRight.svelte';

	const i18n = getContext('i18n');

	export let value = '';
	export let placeholder = '';
	export let ariaLabel = '';
	export let rows = 6;
	export let minSize: number | null = null;
	export let maxSize: number | null = null;
	export let required = false;
	export let readonly = false;
	export let disabled = false;
	export let autoResize = true;
	export let spellcheck = true;
	export let className =
		'w-full rounded-lg px-3.5 py-2 text-sm bg-gray-50 dark:text-gray-300 dark:bg-gray-850 outline-hidden';
	export let containerClassName = '';
	export let showHistoryControls = true;
	export let historyLimit = 100;
	export let historyDebounceMs = 400;
	export let onInput: (event: Event) => void = () => {};
	export let onBlur: (event: FocusEvent) => void = () => {};

	let textareaElement: HTMLTextAreaElement | null = null;

	let undoStack: string[] = [];
	let redoStack: string[] = [];
	let snapshotTimer: ReturnType<typeof setTimeout> | null = null;
	let lastSnapshot = '';
	let lastKnownValue = '';
	let initialized = false;
	let applyingProgrammaticChange = false;

	const normalizeValue = (input: unknown) => String(input ?? '');
	const historyEnabled = () => showHistoryControls && !readonly && !disabled;

	const clearSnapshotTimer = () => {
		if (snapshotTimer) {
			clearTimeout(snapshotTimer);
			snapshotTimer = null;
		}
	};

	const resize = () => {
		if (!autoResize || !textareaElement) {
			return;
		}

		textareaElement.style.height = '';

		let height = textareaElement.scrollHeight;
		if (maxSize && height > maxSize) {
			height = maxSize;
		}
		if (minSize && height < minSize) {
			height = minSize;
		}

		textareaElement.style.height = `${height}px`;
	};

	const resetHistory = (nextValue: string) => {
		clearSnapshotTimer();
		undoStack = [];
		redoStack = [];
		lastSnapshot = nextValue;
		lastKnownValue = nextValue;
	};

	const commitSnapshot = () => {
		if (!historyEnabled()) {
			return;
		}

		clearSnapshotTimer();

		const current = normalizeValue(value);
		if (current === lastSnapshot) {
			return;
		}

		undoStack = [...undoStack.slice(-(historyLimit - 1)), lastSnapshot];
		redoStack = [];
		lastSnapshot = current;
		lastKnownValue = current;
	};

	const scheduleSnapshot = () => {
		if (!historyEnabled()) {
			return;
		}

		clearSnapshotTimer();
		snapshotTimer = setTimeout(() => {
			commitSnapshot();
		}, historyDebounceMs);
	};

	const applyValue = async (nextValue: string) => {
		applyingProgrammaticChange = true;
		value = nextValue;
		lastKnownValue = nextValue;
		await tick();
		resize();
		textareaElement?.focus();
		applyingProgrammaticChange = false;
	};

	const handleUndo = async () => {
		commitSnapshot();
		if (undoStack.length === 0) {
			return;
		}

		const current = normalizeValue(value);
		const previous = undoStack[undoStack.length - 1];

		undoStack = undoStack.slice(0, -1);
		redoStack = [...redoStack.slice(-(historyLimit - 1)), current];
		lastSnapshot = previous;

		await applyValue(previous);
	};

	const handleRedo = async () => {
		clearSnapshotTimer();
		if (redoStack.length === 0) {
			return;
		}

		const current = normalizeValue(value);
		const next = redoStack[redoStack.length - 1];

		redoStack = redoStack.slice(0, -1);
		undoStack = [...undoStack.slice(-(historyLimit - 1)), current];
		lastSnapshot = next;

		await applyValue(next);
	};

	const handleKeydown = async (event: KeyboardEvent) => {
		if (!historyEnabled()) {
			return;
		}

		const lowerKey = event.key.toLowerCase();
		const modPressed = event.metaKey || event.ctrlKey;

		if (modPressed && !event.shiftKey && lowerKey === 'z') {
			event.preventDefault();
			await handleUndo();
			return;
		}

		if (modPressed && ((event.shiftKey && lowerKey === 'z') || lowerKey === 'y')) {
			event.preventDefault();
			await handleRedo();
		}
	};

	onMount(async () => {
		const initialValue = normalizeValue(value);
		resetHistory(initialValue);
		initialized = true;

		await tick();
		resize();
	});

	onDestroy(() => {
		clearSnapshotTimer();
	});

	$: {
		const normalized = normalizeValue(value);
		if (!initialized) {
			lastKnownValue = normalized;
			lastSnapshot = normalized;
		} else if (!applyingProgrammaticChange && normalized !== lastKnownValue) {
			resetHistory(normalized);
			void tick().then(() => {
				resize();
			});
		}
	}
</script>

<div class={`relative ${containerClassName}`.trim()}>
	{#if historyEnabled()}
		<div
			class="pointer-events-none absolute top-2 right-2 z-10 flex items-center gap-1 rounded-full border border-gray-200/80 bg-white/90 px-1 py-0.5 shadow-sm backdrop-blur-sm dark:border-gray-700/80 dark:bg-gray-900/90"
		>
			<Tooltip content={`${$i18n.t('Undo')} (Ctrl+Z)`}>
				<button
					type="button"
					class="pointer-events-auto rounded-full p-1 text-gray-500 transition hover:bg-gray-100 hover:text-gray-700 disabled:cursor-not-allowed disabled:text-gray-300 dark:text-gray-400 dark:hover:bg-gray-800 dark:hover:text-gray-200 dark:disabled:text-gray-600"
					aria-label={$i18n.t('Undo')}
					disabled={undoStack.length === 0}
					on:click={() => {
						void handleUndo();
					}}
				>
					<ArrowUturnLeft className="size-3.5" />
				</button>
			</Tooltip>

			<Tooltip content={`${$i18n.t('Redo')} (Ctrl+Shift+Z)`}>
				<button
					type="button"
					class="pointer-events-auto rounded-full p-1 text-gray-500 transition hover:bg-gray-100 hover:text-gray-700 disabled:cursor-not-allowed disabled:text-gray-300 dark:text-gray-400 dark:hover:bg-gray-800 dark:hover:text-gray-200 dark:disabled:text-gray-600"
					aria-label={$i18n.t('Redo')}
					disabled={redoStack.length === 0}
					on:click={() => {
						void handleRedo();
					}}
				>
					<ArrowUturnRight className="size-3.5" />
				</button>
			</Tooltip>
		</div>
	{/if}

	<textarea
		bind:this={textareaElement}
		bind:value
		{placeholder}
		aria-label={ariaLabel || placeholder}
		class={`${className} ${historyEnabled() ? 'pr-20' : ''}`.trim()}
		style:field-sizing={autoResize ? 'content' : undefined}
		{rows}
		{required}
		{readonly}
		{disabled}
		{spellcheck}
		on:input={(event) => {
			lastKnownValue = normalizeValue(value);
			resize();
			scheduleSnapshot();
			onInput(event);
		}}
		on:focus={() => {
			resize();
		}}
		on:keydown={(event) => {
			void handleKeydown(event);
		}}
		on:blur={(event) => {
			commitSnapshot();
			onBlur(event);
		}}
	></textarea>
</div>
