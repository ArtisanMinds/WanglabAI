<script lang="ts">
	import { v4 as uuidv4 } from 'uuid';
	import { onMount } from 'svelte';
	import { WEBUI_API_BASE_URL } from '$lib/constants';
	import FileTypeIcon from './FileTypeIcon.svelte';
	import Tooltip from './Tooltip.svelte';

	export let fileId: string | undefined = undefined;
	export let name = '';
	export let directory = false;
	export let available = true;
	let seat: HTMLSpanElement;
	let source = '';
	let visible = false;
	let previewSource = '';
	let previewLoading = false;
	let controller: AbortController | undefined;
	const previewId = `file-preview-${uuidv4()}`;
	$: previewable = Boolean(fileId && !directory && available && /\.(png|jpe?g|webp|gif)$/i.test(name));

	async function load(size: number) {
		try {
			const response = await fetch(`${WEBUI_API_BASE_URL}/files/${encodeURIComponent(fileId!)}/thumbnail?size=${size}`, {
				headers: { Authorization: `Bearer ${localStorage.token}` }, signal: controller?.signal
			});
			if (!response.ok) return '';
			const blob = await response.blob();
			return controller?.signal.aborted ? '' : URL.createObjectURL(blob);
		} catch {
			return '';
		}
	}

	async function loadPreview() {
		if (!previewable || previewSource || previewLoading || !controller) return;
		previewLoading = true;
		previewSource = await load(320);
		previewLoading = false;
	}

	onMount(() => {
		if (!previewable) return;
		controller = new AbortController();
		const observer = new IntersectionObserver((entries) => {
			if (entries.some(entry => entry.isIntersecting)) {
				observer.disconnect();
				void load(64).then(value => { source = value; });
			}
		}, { rootMargin: '48px' });
		observer.observe(seat);
		return () => {
			observer.disconnect();
			controller?.abort();
			if (source) URL.revokeObjectURL(source);
			if (previewSource) URL.revokeObjectURL(previewSource);
		};
	});
</script>

<Tooltip as="span" className="inline-flex shrink-0" content={previewable ? name : ''} elementId={previewId}
	placement="right" touch={false} theme="file-preview"
	tippyOptions={{ delay: [250, 0], maxWidth: 'none', appendTo: () => document.body, onShow: () => { void loadPreview(); } }}>
	<span bind:this={seat} class="relative inline-flex size-6 shrink-0 items-center justify-center">
		{#if source}<img src={source} alt="" width="24" height="24" decoding="async" class="absolute inset-0 size-6 rounded-sm object-cover" class:invisible={!visible} on:load={() => (visible = true)} on:error={() => (visible = false)} />{/if}
		{#if !visible}<FileTypeIcon {name} {directory} />{/if}
	</span>
	<div slot="tooltip" class="hidden">
		<div id={previewId} class="file-hover-preview" aria-busy={previewLoading}>
			{#if previewSource || source}<img src={previewSource || source} alt={name} decoding="async" />{/if}
		</div>
	</div>
</Tooltip>

<style>
	.file-hover-preview {
		width: min(320px, calc(100vw - 32px));
		height: 240px;
		display: flex;
		align-items: center;
		justify-content: center;
		padding: 6px;
		border: 1px solid rgb(128 128 128 / 20%);
		border-radius: 6px;
		background: #fff;
		box-shadow: 0 4px 18px rgb(0 0 0 / 14%);
	}
	.file-hover-preview img { max-width: 100%; max-height: 100%; object-fit: contain; }
	:global(.dark) .file-hover-preview { background: #171717; }
	:global(.tippy-box[data-theme='file-preview']) { background: transparent; }
	:global(.tippy-box[data-theme='file-preview'] .tippy-content) { padding: 0; }
</style>
