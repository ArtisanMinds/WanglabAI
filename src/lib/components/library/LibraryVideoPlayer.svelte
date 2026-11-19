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
	import { getContext, onDestroy } from 'svelte';
	import { Maximize, PictureInPicture2, Repeat } from 'lucide-svelte';
	import SegmentedControl from '$lib/components/common/SegmentedControl.svelte';
	import Tooltip from '$lib/components/common/Tooltip.svelte';
	const i18n = getContext<Writable<I18n>>('i18n');

	export let src: string;
	export let kind: 'video' | 'audio' = 'video';
	/** Viewer and file; the position is remembered per user and file in this browser. */
	export let positionKey: string;

	const speeds = [0.5, 0.75, 1, 1.25, 1.5, 2];
	const positionStorage = `librarySupplementPosition:${positionKey}`;
	let media: HTMLMediaElement;
	let rate = speeds.includes(Number(localStorage.getItem('librarySupplementRate'))) ? Number(localStorage.getItem('librarySupplementRate')) : 1;
	let loop = false;
	let resumeAt = 0;
	let savedAt = 0;
	$: if (media) media.playbackRate = rate;

	function loaded() {
		media.playbackRate = rate;
		const saved = Number(localStorage.getItem(positionStorage));
		if (saved > 5 && saved < media.duration - 5) resumeAt = saved;
	}
	function remember() {
		if (!media || !Number.isFinite(media.duration)) return;
		const time = media.currentTime;
		if (media.ended || time < 5 || time > media.duration - 5) localStorage.removeItem(positionStorage);
		else localStorage.setItem(positionStorage, String(Math.floor(time)));
	}
	function progressed() {
		if (resumeAt && media.currentTime > 1) resumeAt = 0;
		if (Math.abs(media.currentTime - savedAt) >= 5) { savedAt = media.currentTime; remember(); }
	}
	function resume() { media.currentTime = resumeAt; resumeAt = 0; void media.play(); }
	function setRate(value: number) { rate = value; localStorage.setItem('librarySupplementRate', String(value)); }
	function seek(delta: number) { media.currentTime = Math.max(0, Math.min(media.duration || 0, media.currentTime + delta)); }
	function fullscreen() {
		if (document.fullscreenElement) void document.exitFullscreen();
		else void media.requestFullscreen?.();
	}
	async function pictureInPicture() {
		try {
			if (document.pictureInPictureElement) await document.exitPictureInPicture();
			else await (media as HTMLVideoElement).requestPictureInPicture();
		} catch { /* Unsupported or blocked by the browser. */ }
	}
	function keydown(event: KeyboardEvent) {
		if (!media || event.metaKey || event.ctrlKey || event.altKey || (event.target as HTMLElement).closest('input, textarea, select')) return;
		const actions: Record<string, () => void> = {
			' ': () => void (media.paused ? media.play() : media.pause()), k: () => void (media.paused ? media.play() : media.pause()),
			ArrowLeft: () => seek(-5), ArrowRight: () => seek(5), j: () => seek(-10), l: () => seek(10),
			m: () => media.muted = !media.muted, ...(kind === 'video' ? { f: fullscreen } : {})
		};
		const action = actions[event.key.length === 1 ? event.key.toLowerCase() : event.key];
		if (!action || ((event.target as HTMLElement).tagName === 'BUTTON' && event.key === ' ')) return;
		event.preventDefault();
		action();
	}
	onDestroy(remember);
</script>

<!-- svelte-ignore a11y-no-noninteractive-tabindex -->
<div role="group" aria-label={$i18n.t('Player')} tabindex="0" class="outline-none" on:keydown={keydown}>
	{#if kind === 'video'}
		<div class="relative aspect-video w-full overflow-hidden rounded-xl bg-black">
			<!-- svelte-ignore a11y-media-has-caption -->
			<video bind:this={media} src={`${src}#t=0.001`} preload="metadata" controls playsinline {loop} class="size-full object-contain"
				on:loadedmetadata={loaded} on:timeupdate={progressed} on:pause={remember} on:ended={remember}></video>
			{#if resumeAt}
				<div class="absolute inset-x-0 top-3 flex justify-center">
					<div class="flex items-center gap-1 rounded-full bg-black/70 p-1 text-xs text-white backdrop-blur">
						<button type="button" class="rounded-full px-3 py-1 hover:bg-white/15" on:click={resume}>{$i18n.t('Resume from {{time}}', { time: clock(resumeAt) })}</button>
						<button type="button" class="rounded-full px-3 py-1 text-white/70 hover:bg-white/15" on:click={() => resumeAt = 0}>{$i18n.t('Start over')}</button>
					</div>
				</div>
			{/if}
		</div>
	{:else}
		<div class="flex h-20 flex-col justify-center gap-1 rounded-xl bg-gray-50 px-3 dark:bg-gray-850">
			<audio bind:this={media} {src} preload="metadata" controls {loop} class="w-full"
				on:loadedmetadata={loaded} on:timeupdate={progressed} on:pause={remember} on:ended={remember}></audio>
			{#if resumeAt}<button type="button" class="self-start px-1 text-xs text-gray-500 hover:text-gray-900 dark:hover:text-white" on:click={resume}>{$i18n.t('Resume from {{time}}', { time: clock(resumeAt) })}</button>{/if}
		</div>
	{/if}
	<div class="mt-2 flex h-8 items-center gap-1 text-xs">
		<SegmentedControl>{#each speeds as value}<button type="button" class="tabular-nums" aria-pressed={rate === value} on:click={() => setRate(value)}>{value}×</button>{/each}</SegmentedControl>
		<Tooltip content={$i18n.t('Loop')}><button type="button" class="player-action" aria-label={$i18n.t('Loop')} aria-pressed={loop} on:click={() => loop = !loop}><Repeat class="size-3.5" /></button></Tooltip>
		{#if kind === 'video'}
			<Tooltip content={$i18n.t('Picture in picture')}><button type="button" class="player-action" aria-label={$i18n.t('Picture in picture')} on:click={pictureInPicture}><PictureInPicture2 class="size-3.5" /></button></Tooltip>
			<Tooltip content={$i18n.t('Full screen')}><button type="button" class="player-action" aria-label={$i18n.t('Full screen')} on:click={fullscreen}><Maximize class="size-3.5" /></button></Tooltip>
		{/if}
		<span class="ml-auto hidden truncate text-gray-400 sm:inline">{$i18n.t(kind === 'video' ? 'Space play · ←/→ 5 s · J/L 10 s · M mute · F full screen' : 'Space play · ←/→ 5 s · J/L 10 s · M mute')}</span>
	</div>
</div>

<style>
	.player-action { display:flex; align-items:center; justify-content:center; width:28px; height:28px; border-radius:8px; color:rgb(107 114 128); }
	.player-action:hover,.player-action[aria-pressed='true'] { background:rgb(128 128 128 / .12); color:inherit; }
</style>
