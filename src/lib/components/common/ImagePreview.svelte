<script lang="ts">
	import { getContext } from 'svelte';
	import panzoom from 'panzoom';
	import fileSaver from 'file-saver';
	import { toast } from 'svelte-sonner';
	import XMark from '$lib/components/icons/XMark.svelte';
	import ArrowDownTray from '$lib/components/icons/ArrowDownTray.svelte';

	export let show = false;
	export let src = '';
	export let alt = '';

	const i18n = getContext('i18n');
	let downloading = false;

	const portal = (node: HTMLElement) => {
		const previousOverflow = document.body.style.overflow;
		const opener = document.activeElement;
		document.body.appendChild(node);
		document.body.style.overflow = 'hidden';
		node.focus();
		const closeOnEscape = (event: KeyboardEvent) => {
			if (event.key === 'Escape') show = false;
		};
		window.addEventListener('keydown', closeOnEscape);
		return {
			destroy() {
				window.removeEventListener('keydown', closeOnEscape);
				document.body.style.overflow = previousOverflow;
				node.remove();
				if (opener instanceof HTMLElement) opener.focus();
			}
		};
	};

	const zoom = (node: HTMLImageElement) => {
		const instance = panzoom(node, { bounds: true, boundsPadding: 0.1, zoomSpeed: 0.065 });
		return { destroy: () => instance.dispose() };
	};

	const downloadImage = async () => {
		downloading = true;
		try {
			const url = new URL(src, window.location.origin);
			if (url.origin === window.location.origin && /^\/api\/v1\/files\/[^/]+\/content$/.test(url.pathname)) {
				url.searchParams.set('attachment', 'true');
			}
			const response = await fetch(url, { credentials: 'same-origin', cache: 'no-store' });
			if (!response.ok) throw new Error(response.statusText);
			const blob = await response.blob();
			const extension = (blob.type.split('/')[1] || 'png').replace('svg+xml', 'svg');
			const filename = /\.[a-z0-9]{2,5}$/i.test(alt)
				? alt
				: `${$i18n.t('Generated Image').toLowerCase().replaceAll(' ', '_')}.${extension}`;
			fileSaver.saveAs(blob, filename);
		} catch {
			toast.error($i18n.t('Failed to download file'));
		} finally {
			downloading = false;
		}
	};
</script>

{#if show}
	<div
		use:portal
		role="dialog"
		aria-modal="true"
		aria-label={$i18n.t('Image preview')}
		tabindex="-1"
		class="fixed inset-0 z-9999 flex h-dvh w-full items-center justify-center overflow-hidden bg-black text-white outline-hidden"
	>
		<div class="absolute inset-x-0 top-0 z-20 flex items-center justify-between">
			<button type="button" class="p-5" aria-label={$i18n.t('Close')} on:click={() => (show = false)}>
				<XMark className="size-6" />
			</button>
			<button type="button" class="p-5 disabled:opacity-50" aria-label={$i18n.t('Download image')}
				disabled={downloading} on:click={downloadImage}>
				<ArrowDownTray className="size-6" />
			</button>
		</div>
		<img use:zoom {src} {alt} class="max-h-full max-w-full select-none object-contain" draggable="false" />
	</div>
{/if}
