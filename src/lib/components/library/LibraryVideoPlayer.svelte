<script context="module" lang="ts">
	/** 83.4 → "1:23"; hours when needed. */
	export const clock = (seconds: number) => {
		const value = Math.floor(seconds);
		const parts = [Math.floor(value / 3600), Math.floor(value / 60) % 60, value % 60];
		return (parts[0] ? parts : parts.slice(1)).map((part, index) => index ? String(part).padStart(2, '0') : String(part)).join(':');
	};
</script>

<script lang="ts">
	import type { Writable } from 'svelte/store';
	import type { i18n as I18n } from 'i18next';
	import { getContext } from 'svelte';
	import { Download, Maximize, PictureInPicture2, Repeat, RotateCw } from 'lucide-svelte';
	import SegmentedControl from '$lib/components/common/SegmentedControl.svelte';
	import Spinner from '$lib/components/common/Spinner.svelte';
	import Tooltip from '$lib/components/common/Tooltip.svelte';
	const i18n = getContext<Writable<I18n>>('i18n');

	export let src: string;
	export let downloadUrl: string;
	export let name: string;
	export let kind: 'video' | 'audio' = 'video';
	/** Viewer and file; the position is remembered per user and file in this browser. */
	export let positionKey: string;
	export let fill = false;

	const speeds = [0.5, 0.75, 1, 1.25, 1.5, 2];
	$: positionStorage = `librarySupplementPosition:${positionKey}`;
	$: sourceKey = `${src}:${positionStorage}`;
	$: error = failure?.source === sourceKey ? failure?.message : null;
	let media: HTMLMediaElement | null = null;
	let loading = true;
	let failure: { source: string; message: string } | null = null;
	let rate = speeds.includes(Number(localStorage.getItem('librarySupplementRate'))) ? Number(localStorage.getItem('librarySupplementRate')) : 1;
	let loop = false;
	let resumeAt = 0;
	let savedAt = 0;
	$: if (media) media.playbackRate = rate;

	function attach(node: HTMLMediaElement) {
		media = node;
		loading = true;
		resumeAt = 0;
		savedAt = 0;
		const storage = positionStorage;
		const controller = new AbortController();
		node.addEventListener('error', () => { void failed(node, controller.signal); }, { signal: controller.signal });
		node.src = src;
		return {
			destroy() {
				controller.abort();
				remember(node, storage);
				if (media === node) media = null;
				node.pause();
				node.removeAttribute('src');
				node.load();
			}
		};
	}
	function loaded(event: Event) {
		const node = event.currentTarget as HTMLMediaElement;
		if (node !== media) return;
		loading = false;
		node.playbackRate = rate;
		const saved = Number(localStorage.getItem(positionStorage));
		if (saved >= 5 && saved < node.duration - 5) resumeAt = saved;
	}
	async function failed(node: HTMLMediaElement, signal: AbortSignal) {
		const code = node.error?.code;
		if (node !== media || code === 1) return;
		const source = sourceKey;
		let message = 'Could not load the media file.';
		if (code === 3) message = 'The browser could not decode this media.';
		if (code === 4) {
			// The media element also reports an unsupported source when its HTTP request fails.
			const response = await fetch(src, { method: 'HEAD', credentials: 'same-origin', signal }).catch(() => null);
			if (response?.ok) message = 'The browser could not play this media.';
		}
		if (!signal.aborted && node === media) failure = { source, message };
	}
	function remember(node = media, storage = positionStorage) {
		if (!node || !Number.isFinite(node.duration)) return;
		const time = node.currentTime;
		if (resumeAt && time < 5) return;
		if (node.ended || time < 5 || time > node.duration - 5) localStorage.removeItem(storage);
		else localStorage.setItem(storage, String(Math.floor(time)));
	}
	function progressed() {
		if (!media) return;
		if (resumeAt && media.currentTime > 1) resumeAt = 0;
		if (Math.abs(media.currentTime - savedAt) >= 5) { savedAt = media.currentTime; remember(); }
	}
	function play() { void media?.play().catch(() => {}); }
	function resume() { if (media) { media.currentTime = resumeAt; resumeAt = 0; play(); } }
	function setRate(value: number) { rate = value; localStorage.setItem('librarySupplementRate', String(value)); }
	function seek(delta: number) { if (media) media.currentTime = Math.max(0, Math.min(media.duration || 0, media.currentTime + delta)); }
	function fullscreen() {
		if (document.fullscreenElement) void document.exitFullscreen();
		else void media?.requestFullscreen?.();
	}
	async function pictureInPicture() {
		try {
			if (document.pictureInPictureElement) await document.exitPictureInPicture();
			else await (media as HTMLVideoElement).requestPictureInPicture();
		} catch { /* Unsupported or blocked by the browser. */ }
	}
	function keydown(event: KeyboardEvent) {
		const node = media;
		if (!node || loading || event.metaKey || event.ctrlKey || event.altKey || (event.target as HTMLElement).closest('input, textarea, select')) return;
		const actions: Record<string, () => void> = {
			' ': () => node.paused ? play() : node.pause(), k: () => node.paused ? play() : node.pause(),
			ArrowLeft: () => seek(-5), ArrowRight: () => seek(5), j: () => seek(-10), l: () => seek(10),
			m: () => node.muted = !node.muted, ...(kind === 'video' ? { f: fullscreen } : {})
		};
		const action = actions[event.key.length === 1 ? event.key.toLowerCase() : event.key];
		if (!action || ((event.target as HTMLElement).closest('button, a') && event.key === ' ')) return;
		event.preventDefault();
		action();
	}
</script>

<!-- svelte-ignore a11y-no-noninteractive-tabindex a11y-no-noninteractive-element-interactions -->
<div role="group" aria-label={$i18n.t('Player')} tabindex="0" class="outline-none" class:player-fill={fill && kind === 'video'} on:keydown={keydown}>
	<div class="relative w-full overflow-hidden rounded-xl {kind === 'video' ? 'player-video aspect-video bg-black' : 'flex min-h-20 flex-col justify-center bg-gray-50 px-3 dark:bg-gray-850'}">
		{#if error}
			<div class="flex flex-col items-center justify-center gap-2 px-2 py-3 text-center text-xs {kind === 'video' ? 'absolute inset-0 text-white' : ''}">
				<p role="alert">{$i18n.t(error)}</p>
				<div class="flex flex-wrap items-center justify-center gap-2">
					<button type="button" class="media-command" on:click={() => failure = null}><RotateCw class="size-3.5" />{$i18n.t('Retry')}</button>
					<a class="media-command" href={downloadUrl} download={name}><Download class="size-3.5" />{$i18n.t('Download original')}</a>
				</div>
			</div>
		{:else}
			{#key sourceKey}
				{#if kind === 'video'}
					<!-- svelte-ignore a11y-media-has-caption -->
					<video use:attach preload="metadata" controls playsinline {loop} aria-label={name} class="size-full object-contain"
						on:loadedmetadata={loaded} on:timeupdate={progressed} on:pause={() => remember()} on:ended={() => remember()}></video>
				{:else}
					<audio use:attach preload="metadata" controls {loop} aria-label={name} class="w-full" class:invisible={loading}
						on:loadedmetadata={loaded} on:timeupdate={progressed} on:pause={() => remember()} on:ended={() => remember()}></audio>
				{/if}
			{/key}
			{#if loading}
				<div role="status" class="pointer-events-none absolute inset-0 flex items-center justify-center gap-2 text-xs {kind === 'video' ? 'text-white' : 'text-gray-500'}">
					<Spinner className="size-4" /><span>{$i18n.t('Loading media')}</span>
				</div>
			{:else if resumeAt}
				{#if kind === 'video'}
					<div class="absolute inset-x-0 top-3 flex justify-center">
						<div class="flex items-center gap-1 rounded-full bg-black/70 p-1 text-xs text-white backdrop-blur">
							<button type="button" class="rounded-full px-3 py-1 hover:bg-white/15" on:click={resume}>{$i18n.t('Resume from {{time}}', { time: clock(resumeAt) })}</button>
							<button type="button" class="rounded-full px-3 py-1 text-white/70 hover:bg-white/15" on:click={() => resumeAt = 0}>{$i18n.t('Start over')}</button>
						</div>
					</div>
				{:else}
					<button type="button" class="self-start px-1 text-xs text-gray-500 hover:text-gray-900 dark:hover:text-white" on:click={resume}>{$i18n.t('Resume from {{time}}', { time: clock(resumeAt) })}</button>
				{/if}
			{/if}
		{/if}
	</div>
	{#if !error}
	<div class="mt-2 flex h-8 shrink-0 items-center gap-1 text-xs">
		<SegmentedControl>{#each speeds as value}<button type="button" class="tabular-nums" aria-pressed={rate === value} on:click={() => setRate(value)}>{value}×</button>{/each}</SegmentedControl>
		<Tooltip content={$i18n.t('Loop')}><button type="button" class="player-action" aria-label={$i18n.t('Loop')} aria-pressed={loop} on:click={() => loop = !loop}><Repeat class="size-3.5" /></button></Tooltip>
		{#if kind === 'video'}
			<Tooltip content={$i18n.t('Picture in picture')}><button type="button" class="player-action" aria-label={$i18n.t('Picture in picture')} on:click={pictureInPicture}><PictureInPicture2 class="size-3.5" /></button></Tooltip>
			<Tooltip content={$i18n.t('Full screen')}><button type="button" class="player-action" aria-label={$i18n.t('Full screen')} on:click={fullscreen}><Maximize class="size-3.5" /></button></Tooltip>
		{/if}
	</div>
	{/if}
</div>

<style>
	.player-fill { display:flex; flex-direction:column; height:100%; }
	.player-fill .player-video { flex:1; min-height:120px; aspect-ratio:auto; }
	.player-action { display:flex; align-items:center; justify-content:center; width:28px; height:28px; border-radius:8px; color:rgb(107 114 128); }
	.player-action:hover,.player-action[aria-pressed='true'] { background:rgb(128 128 128 / .12); color:inherit; }
	.media-command { display:inline-flex; align-items:center; gap:6px; border-radius:8px; padding:6px 8px; background:rgb(128 128 128 / .2); }
	.media-command:hover { background:rgb(128 128 128 / .35); }
</style>
