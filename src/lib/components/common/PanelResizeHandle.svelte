<script lang="ts">
	import { onDestroy } from 'svelte';

	export let value: number;
	export let min = 240;
	export let max = 800;
	export let direction: 1 | -1 = 1;
	export let defaultValue: number | undefined = undefined;
	export let label: string;
	export let className = '';
	export let position = '-6px';
	export let onResize: (value: number) => void;
	export let onCommit: ((value: number) => void) | undefined = undefined;
	let handle: HTMLButtonElement;
	let pointer: number | null = null;
	let startX = 0;
	let startValue = 0;
	let latestX = 0;
	let frame = 0;
	let resized = value;
	const clamp = (width: number) => Math.max(min, Math.min(Math.max(min, max), width));
	function apply() {
		frame = 0;
		resized = clamp(startValue + (latestX - startX) * direction);
		onResize(resized);
	}
	function start(event: PointerEvent) {
		if (event.button !== 0 || !event.isPrimary || pointer !== null) return;
		event.preventDefault(); pointer = event.pointerId;
		handle.setPointerCapture(pointer);
		startX = latestX = event.clientX; startValue = resized = value;
		document.documentElement.setAttribute('data-panel-resizing', '');
	}
	function end() {
		if (pointer === null) return;
		cancelAnimationFrame(frame); apply();
		const previous = pointer; pointer = null;
		if (handle.hasPointerCapture(previous)) handle.releasePointerCapture(previous);
		document.documentElement.removeAttribute('data-panel-resizing');
		onCommit?.(resized);
	}
	function move(event: PointerEvent) {
		if (event.pointerId !== pointer) return;
		if (!(event.buttons & 1)) { end(); return; }
		latestX = event.clientX;
		if (!frame) frame = requestAnimationFrame(apply);
	}
	function key(event: KeyboardEvent) {
		if (event.key === 'Escape') { end(); return; }
		if (!['ArrowLeft', 'ArrowRight', 'Home'].includes(event.key)) return;
		event.preventDefault();
		resized = clamp(event.key === 'Home' ? defaultValue ?? (min + max) / 2 : value + (event.key === 'ArrowRight' ? 24 : -24) * direction);
		onResize(resized); onCommit?.(resized);
	}
	onDestroy(() => { end(); cancelAnimationFrame(frame); });
</script>

<button bind:this={handle} type="button" class="panel-resizer {className}" style:left={position} aria-label={label} title={label} on:pointerdown={start} on:pointermove={move} on:pointerup={end} on:pointercancel={end} on:lostpointercapture={end} on:keydown={key}></button>

<style>
	.panel-resizer { position: absolute; inset-block: 0; z-index: 30; width: 12px; padding: 0; background: transparent; touch-action: none; cursor: col-resize; outline: none; }
	.panel-resizer::after { content: ''; position: absolute; left: 5px; top: 0; bottom: 0; width: 2px; background: rgb(156 163 175 / .25); transition: background .15s; }
	.panel-resizer:hover::after, .panel-resizer:focus-visible::after { background: #9ca3af; }
	:global(html[data-panel-resizing] body) { user-select: none; cursor: col-resize; }
	:global(html[data-panel-resizing] iframe) { pointer-events: none; }
</style>
