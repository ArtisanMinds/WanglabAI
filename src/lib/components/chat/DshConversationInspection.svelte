<script lang="ts">
	import { getContext, onDestroy, onMount } from 'svelte';
	import type { i18n as I18n } from 'i18next';
	import type { Writable } from 'svelte/store';
	import { WEBUI_BUILD_HASH } from '$lib/constants';
	import { settings, theme } from '$lib/stores';
	import { normalizeTextScale } from '$lib/utils/text-scale';
	import { saveUISettings } from '$lib/utils/uiSettings';
	import { toast } from 'svelte-sonner';
	import { freezeDuringSidebarResize } from '$lib/utils/iframeResize';
	import {
		DSH_DOCX_PREVIEW_RESULT_MESSAGE, DSH_PPTX_PREVIEW_RESULT_MESSAGE,
		DSH_CHAT_REBIND_MESSAGE, DSH_CHAT_REBOUND_MESSAGE,
		dshDocxPreviewRequest, dshPptxPreviewRequest, dshRuntimeStateMessage,
		isDshReadyMessage, renderDshDocxPreview, renderDshPptxPreview
	} from '$lib/utils/dshSurface';
	import Spinner from '$lib/components/common/Spinner.svelte';

	export let source: string;
	export let revision = 0;
	export let binding: { sessionId: string; root: string; modelId: string; chatId: string; [key: string]: unknown } | null = null;
	export let chatTitle = '';
	const i18n: Writable<I18n> = getContext('i18n');
	let frame: HTMLIFrameElement;
	let ready = false;
	let failed = false;
	let timer: ReturnType<typeof setTimeout> | null = null;
	let generation = 0;
	let frameSource = '';
	let documentKey = '';
	let requestedSource = '';
	let documentReady = false;
	let rebindRequestId = '';
	let sessionId: string | null = null;
	let workspaceRoot: string | null = null;
	let runtime: ReturnType<typeof dshRuntimeStateMessage> = null;
	const previewRequests = new Set<string>();
	let ImagePreview: typeof import('$lib/components/common/ImagePreview.svelte').default;
	let imageSource = '';
	let imageAlt = '';
	let showImage = false;
	let FileItemModal: typeof import('$lib/components/common/FileItemModal.svelte').default;
	let previewFile: { id: string; type: string; name: string } | null = null;
	let showFile = false;

	$: locale = $i18n.language.toLowerCase().startsWith('zh') ? 'zh' : 'en';
	const resetFrame = () => {
		generation += 1;
		ready = false;
		failed = false;
		sessionId = null;
		workspaceRoot = null;
		runtime = null;
		rebindRequestId = '';
		previewRequests.clear();
		if (timer) clearTimeout(timer);
		timer = setTimeout(() => { if (!ready) failed = true; }, 20000);
	};

	const selectSource = (nextSource: string, nextLocale: string, nextRevision: number, nextBinding: typeof binding) => {
		const key = `${nextLocale}:${nextRevision}`;
		if (!frameSource || key !== documentKey || (!nextBinding && requestedSource !== nextSource)) {
			resetFrame();
			documentReady = false;
			documentKey = key;
			requestedSource = nextSource;
			frameSource = `${nextSource}?${new URLSearchParams({ locale: nextLocale, v: WEBUI_BUILD_HASH, revision: String(nextRevision) })}`;
		} else if (nextSource !== requestedSource && documentReady && nextBinding) {
			resetFrame();
			requestedSource = nextSource;
			rebindRequestId = crypto.randomUUID();
			frame.contentWindow?.postMessage({
				type: DSH_CHAT_REBIND_MESSAGE, requestId: rebindRequestId,
				basePath: nextSource.replace(/\/$/, ''), sessionId: nextBinding.sessionId,
				workspaceRoot: nextBinding.root, modelId: nextBinding.modelId,
				chatTitle, workspace: nextBinding
			}, window.location.origin);
		}
	};
	$: selectSource(source, locale, revision, binding);

	const finishStartup = () => {
		if (source !== requestedSource || rebindRequestId || sessionId === null || runtime?.sessionId !== sessionId) return;
		ready = runtime.ready;
		failed = !runtime.ready;
		if (timer) clearTimeout(timer);
	};

	const publishPreferences = (selectedTheme: string, preferences: typeof $settings) => {
		frame?.contentWindow?.postMessage({
			type: 'wangh:dsh:preferences', theme: selectedTheme,
			textScale: normalizeTextScale(preferences?.textScale),
			transcriptView: preferences?.transcriptView ?? 'normal',
			wrapCodeBlocks: preferences?.wrapCodeBlocks ?? false,
			collapseCodeBlocks: preferences?.collapseCodeBlocks ?? false,
			expandDetails: preferences?.expandDetails ?? false,
		}, window.location.origin);
	};
	$: if (ready) publishPreferences($theme, $settings);

	const onMessage = async (event: MessageEvent) => {
		if (event.origin !== window.location.origin || event.source !== frame?.contentWindow) return;
		if (event.data?.type === DSH_CHAT_REBOUND_MESSAGE) {
			if (!rebindRequestId || event.data.requestId !== rebindRequestId || source !== requestedSource) return;
			if (typeof event.data.error === 'string') {
				failed = true;
				if (timer) clearTimeout(timer);
				return;
			}
			if (event.data.sessionId !== binding?.sessionId || event.data.workspaceRoot !== binding?.root) return;
			rebindRequestId = '';
			sessionId = binding.sessionId;
			workspaceRoot = binding.root;
			finishStartup();
			return;
		}
		const runtimeState = dshRuntimeStateMessage(event, window.location.origin, frame.contentWindow);
		if (runtimeState !== null) {
			runtime = runtimeState;
			finishStartup();
			return;
		}
		if (event.data?.type === 'wangh:dsh:preferences-request') {
			publishPreferences($theme, $settings);
		} else if (event.data?.type === 'wangh:dsh:code-wrap' && typeof event.data.wrapCodeBlocks === 'boolean') {
			if (!await saveUISettings({ wrapCodeBlocks: event.data.wrapCodeBlocks })) toast.error($i18n.t('Failed to update settings'));
			publishPreferences($theme, $settings);
		} else if (isDshReadyMessage(event, window.location.origin, frame?.contentWindow)) {
			documentReady = true;
			sessionId = typeof event.data.sessionId === 'string' ? event.data.sessionId : null;
			workspaceRoot = typeof event.data.workspaceRoot === 'string' ? event.data.workspaceRoot : null;
			selectSource(source, locale, revision, binding);
			finishStartup();
		} else if (event.data?.type === 'wangh:dsh:image-preview' && typeof event.data.src === 'string') {
			ImagePreview ??= (await import('$lib/components/common/ImagePreview.svelte')).default;
			imageSource = event.data.src;
			imageAlt = typeof event.data.alt === 'string' ? event.data.alt : '';
			showImage = true;
		} else if (event.data?.type === 'wangh:dsh:file-preview' && typeof event.data.src === 'string') {
			const match = /^\/api\/v1\/files\/([a-zA-Z0-9_-]+)\/content$/.exec(event.data.src);
			if (!match) return;
			FileItemModal ??= (await import('$lib/components/common/FileItemModal.svelte')).default;
			previewFile = { id: match[1], type: 'file', name: $i18n.t('File') };
			showFile = true;
		} else if (sessionId !== null && workspaceRoot !== null) {
			const target = frame.contentWindow;
			const expected = { sessionId, workspaceRoot };
			const docx = dshDocxPreviewRequest(event, window.location.origin, target, expected);
			const pptx = docx ? null : dshPptxPreviewRequest(event, window.location.origin, target, expected);
			const request = docx ?? pptx;
			if (!request || !target || previewRequests.has(request.requestId)) return;
			const requestGeneration = generation;
			if (previewRequests.size >= 2) {
				target.postMessage({
					type: docx ? DSH_DOCX_PREVIEW_RESULT_MESSAGE : DSH_PPTX_PREVIEW_RESULT_MESSAGE,
					requestId: request.requestId, sessionId, path: request.path, ok: false, code: 'busy'
				}, event.origin);
				return;
			}
			previewRequests.add(request.requestId);
			try {
				const result = docx
					? await renderDshDocxPreview(docx, async (buffer) => {
						const { convertDocxPreview } = await import('$lib/utils/docxPreview');
						return convertDocxPreview(buffer);
					})
					: await renderDshPptxPreview(pptx!, async (buffer) => {
						const { pptxToImages } = await import('$lib/utils/pptxToHtml');
						return pptxToImages(buffer);
					});
				if (requestGeneration !== generation || frame?.contentWindow !== target) return;
				target.postMessage(result, event.origin,
					result.type === DSH_DOCX_PREVIEW_RESULT_MESSAGE && result.ok
						? result.images.map((image) => image.buffer) : []);
			} finally {
				if (requestGeneration === generation) previewRequests.delete(request.requestId);
			}
		}
	};

	onMount(() => {
		window.addEventListener('message', onMessage);
		return () => window.removeEventListener('message', onMessage);
	});
	onDestroy(() => {
		generation += 1;
		previewRequests.clear();
		if (timer) clearTimeout(timer);
	});
</script>

<div class="relative h-full min-h-0 w-full">
	{#key frameSource}
		<iframe use:freezeDuringSidebarResize bind:this={frame} src={frameSource} title={$i18n.t('Read-only')}
			class="h-full w-full border-0" class:invisible={!ready} allow="clipboard-write"></iframe>
	{/key}
	{#if failed}
		<div class="absolute inset-0 flex flex-col items-center justify-center gap-3 bg-white/95 text-sm text-gray-500 dark:bg-gray-900/95" role="alert">
			<p>{$i18n.t('Could not open conversation')}</p>
			<button type="button" class="rounded-lg px-3 py-1.5 hover:bg-gray-100 dark:hover:bg-gray-850"
				on:click={() => revision += 1}>{$i18n.t('Retry')}</button>
		</div>
	{:else if !ready}
		<div class="absolute inset-0 flex items-center justify-center bg-white/95 dark:bg-gray-900/95"
			role="status" aria-label={$i18n.t('Loading conversation')}>
			<Spinner className="size-5" />
		</div>
	{/if}
</div>

{#if ImagePreview && showImage}
	<svelte:component this={ImagePreview} bind:show={showImage} src={imageSource} alt={imageAlt} />
{/if}
{#if FileItemModal && previewFile && showFile}
	<svelte:component this={FileItemModal} bind:show={showFile} item={previewFile} />
{/if}
