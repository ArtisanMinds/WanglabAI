<script lang="ts" context="module">
	import type { renderToString as katexRenderToString } from 'katex';

	// Module-level singleton: load katex once, share across all KatexRenderer instances
	let katexRenderer: Promise<typeof katexRenderToString> | null = null;
	function getKatexRenderer(): Promise<typeof katexRenderToString> {
		if (!katexRenderer) {
			katexRenderer = Promise.all([
				import('katex'),
				import('katex/contrib/mhchem'),
				import('katex/dist/katex.min.css')
			]).then(([katex]) => katex.renderToString);
		}
		return katexRenderer;
	}
</script>

<script lang="ts">
	import { onMount, getContext } from 'svelte';
	import { clipboardHtml, writeClipboard } from '$lib/utils/markdown-copy';
	import { toast } from 'svelte-sonner';
	import type { Writable } from 'svelte/store';

	const i18n =
		getContext<Writable<{ t: (key: string, options?: Record<string, any>) => string }>>('i18n');

	export let content: string;
	export let displayMode: boolean = false;

	let renderToString: typeof katexRenderToString | null = null;

	const escapeHtml = (value: string) =>
		value.replaceAll('&', '&amp;').replaceAll('<', '&lt;').replaceAll('>', '&gt;');

	const renderKatex = (value: string, isDisplayMode: boolean) => {
		if (!renderToString) {
			return '';
		}

		try {
			return renderToString(value, { displayMode: isDisplayMode, throwOnError: false });
		} catch {
			return escapeHtml(value);
		}
	};

	let renderedHTML = '';
	$: renderedHTML = renderToString ? renderKatex(content, displayMode) : '';

	onMount(async () => {
		renderToString = await getKatexRenderer();
	});
</script>

{#if renderToString && renderedHTML}
	<!-- svelte-ignore a11y-click-events-have-key-events -->
	<!-- svelte-ignore a11y-no-static-element-interactions -->
	<svelte:element
		this={displayMode ? 'div' : 'span'}
		class="cursor-pointer"
		on:click={async (event) => {
			const container = document.createElement('div');
			container.appendChild(event.currentTarget.cloneNode(true));
			if (await writeClipboard(content, clipboardHtml(container))) {
				toast.success($i18n.t('Copied to clipboard'));
			} else {
				toast.error($i18n.t('Failed to copy text'));
			}
		}}
	>
		{@html renderedHTML}
	</svelte:element>
{/if}
