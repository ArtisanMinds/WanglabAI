<script lang="ts">
	import { v4 as uuidv4 } from 'uuid';
	import { getContext, onDestroy, onMount } from 'svelte';
	import type { i18n as I18n } from 'i18next';
	import type { Writable } from 'svelte/store';
	import { WEBUI_BUILD_HASH } from '$lib/constants';
	import { settings, theme } from '$lib/stores';
	import { saveUISettings } from '$lib/utils/uiSettings';
	import { toast } from 'svelte-sonner';
	import { freezeDuringSidebarResize } from '$lib/utils/iframeResize';
	import { resolveDshFileAttachment } from '$lib/apis/files';
	import { createDshOfficePreviewBridge } from '$lib/utils/dshOfficePreviewBridge';
	import {
		DSH_CHAT_REBIND_MESSAGE, DSH_CHAT_REBOUND_MESSAGE,
		createDshPreferencesMessage, dshRuntimeStateMessage, isDshReadyMessage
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
	let frameSource = '';
	let frameDocumentId = 0;
	let documentKey = '';
	let requestedSource = '';
	let documentReady = false;
	let rebindRequestId = '';
	let sessionId: string | null = null;
	let workspaceRoot: string | null = null;
	let runtime: ReturnType<typeof dshRuntimeStateMessage> = null;
	const officePreview = createDshOfficePreviewBridge();
	let ImagePreview: typeof import('$lib/components/common/ImagePreview.svelte').default;
	let imageSource = '';
	let imageAlt = '';
	let showImage = false;
	let FileItemModal: typeof import('$lib/components/common/FileItemModal.svelte').default;
	let previewFile: { id: string; type: string; name: string } | null = null;
	let showFile = false;
	let previewOwner = 0;

	$: locale = $i18n.language.toLowerCase().startsWith('zh') ? 'zh' : 'en';
	const resetFrame = () => {
		previewOwner += 1;
		ready = false;
		failed = false;
		sessionId = null;
		workspaceRoot = null;
		runtime = null;
		rebindRequestId = '';
		officePreview.clear();
		showImage = false;
		showFile = false;
		if (timer) clearTimeout(timer);
		timer = setTimeout(() => { if (!ready) failed = true; }, 20000);
	};

	const selectSource = (nextSource: string, nextLocale: string, nextRevision: number, nextBinding: typeof binding) => {
		const key = String(nextRevision);
		if (!frameSource || key !== documentKey ||
			(requestedSource !== nextSource && (!documentReady || failed || !nextBinding))) {
			resetFrame();
			documentReady = false;
			documentKey = key;
			requestedSource = nextSource;
			// Abandoned startups need a new WindowProxy; resident rebinds keep theirs.
			frameDocumentId += 1;
			frameSource = `${nextSource}?${new URLSearchParams({ locale: nextLocale, v: WEBUI_BUILD_HASH, revision: String(nextRevision) })}`;
		} else if (nextSource !== requestedSource && documentReady && nextBinding) {
			resetFrame();
			requestedSource = nextSource;
			rebindRequestId = uuidv4();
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
		// ready:false is an intermediate runtime state, not a load failure.
		if (runtime.ready || runtime.error !== undefined) {
			ready = runtime.ready;
			failed = !runtime.ready;
			if (timer) clearTimeout(timer);
		}
	};

	const publishPreferences = (selectedTheme: string, preferences: typeof $settings, selectedLocale: string) => {
		frame?.contentWindow?.postMessage(
			createDshPreferencesMessage(selectedTheme, preferences, preferences.backgroundImageUrl ?? '', selectedLocale),
			window.location.origin
		);
	};
	$: if (ready) publishPreferences($theme, $settings, locale);

	const onMessage = async (event: MessageEvent) => {
		if (event.origin !== window.location.origin || event.source !== frame?.contentWindow ||
			frame?.getAttribute('src') !== frameSource || source !== requestedSource) return;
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
			publishPreferences($theme, $settings, locale);
		} else if (event.data?.type === 'wangh:dsh:code-wrap' && typeof event.data.wrapCodeBlocks === 'boolean') {
			if (!await saveUISettings({ wrapCodeBlocks: event.data.wrapCodeBlocks })) toast.error($i18n.t('Failed to update settings'));
			publishPreferences($theme, $settings, locale);
		} else if (event.data?.type === 'wangh:dsh:code-render' && typeof event.data.renderCodeBlocks === 'boolean') {
			if (!await saveUISettings({ renderCodeBlocks: event.data.renderCodeBlocks })) toast.error($i18n.t('Failed to update settings'));
			publishPreferences($theme, $settings, locale);
		} else if (isDshReadyMessage(event, window.location.origin, frame?.contentWindow)) {
			documentReady = true;
			sessionId = typeof event.data.sessionId === 'string' ? event.data.sessionId : null;
			workspaceRoot = typeof event.data.workspaceRoot === 'string' ? event.data.workspaceRoot : null;
			selectSource(source, locale, revision, binding);
			finishStartup();
		} else if (event.data?.type === 'wangh:dsh:image-preview' && typeof event.data.src === 'string') {
			if (!ready) return;
			const owner = previewOwner;
			const previewSession = sessionId;
			ImagePreview ??= (await import('$lib/components/common/ImagePreview.svelte')).default;
			if (owner !== previewOwner || event.source !== frame?.contentWindow ||
				previewSession !== sessionId || source !== requestedSource || !ready) return;
			imageSource = event.data.src;
			imageAlt = typeof event.data.alt === 'string' ? event.data.alt : '';
			showImage = true;
		} else if (event.data?.type === 'wangh:dsh:file-preview') {
			if (!ready) return;
			const owner = previewOwner;
			const previewSession = sessionId;
			try {
				const match = typeof event.data.src === 'string' ? /^\/api\/v1\/files\/([a-zA-Z0-9_-]+)\/content$/.exec(event.data.src) : null;
				const id = event.data.attachment ? await resolveDshFileAttachment(localStorage.token, event.data.attachment) : match?.[1];
				if (!id) return;
				FileItemModal ??= (await import('$lib/components/common/FileItemModal.svelte')).default;
				if (owner !== previewOwner || event.source !== frame?.contentWindow ||
					previewSession !== sessionId || source !== requestedSource || !ready) return;
				previewFile = { id, type: 'file', name: $i18n.t('File') };
				showFile = true;
			} catch {
				if (owner === previewOwner && previewSession === sessionId && ready) toast.error($i18n.t('Failed to load file'));
			}
		} else if (sessionId !== null && workspaceRoot !== null) {
			await officePreview.handle(event, window.location.origin, frame.contentWindow, {
				sessionId, workspaceRoot
			});
		}
	};

	onMount(() => {
		window.addEventListener('message', onMessage);
		return () => window.removeEventListener('message', onMessage);
	});
	onDestroy(() => {
		previewOwner += 1;
		officePreview.clear();
		if (timer) clearTimeout(timer);
	});
</script>

<div class="relative h-full min-h-0 w-full">
	{#key frameDocumentId}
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
