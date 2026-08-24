<script lang="ts">
	import { getContext, onDestroy, onMount } from 'svelte';
	import type { i18n as I18n } from 'i18next';
	import type { Writable } from 'svelte/store';

	import { WEBUI_API_BASE_URL } from '$lib/constants';
	import Spinner from '$lib/components/common/Spinner.svelte';
	import {
		DSH_PROMPT_ACCEPTED_MESSAGE,
		DSH_PPTX_PREVIEW_REQUEST_MESSAGE,
		DSH_PPTX_PREVIEW_RESULT_MESSAGE,
		DSH_WORKSPACE_BOUND_MESSAGE,
		dshPptxPreviewRequest,
		dshWorkspaceBindingMessage,
		isDshFrameMessage,
		isDshReadyMessage,
		renderDshPptxPreview,
		resolveDshSurfaceLocation,
		type DshPptxPreviewResult,
		type DshSurfaceLocation
	} from '$lib/utils/dshSurface';

	export let chatId: string;
	export let modelId = '';
	export let locale = '';
	export let onPromptAccepted: (text: string) => void = () => {};

	type Phase = 'starting' | 'loading' | 'ready' | 'error';

	const i18n: Writable<I18n> = getContext('i18n');
	let frameSource = '';
	let phase: Phase = 'starting';
	let error = '';
	let generation = 0;
	let startupTimer: ReturnType<typeof setTimeout> | null = null;
	let startupHintTimer: ReturnType<typeof setTimeout> | null = null;
	let showStartupHint = false;
	let frame: HTMLIFrameElement | null = null;
	let frameLocation: DshSurfaceLocation | null = null;
	let frameSessionId: string | null = null;
	let frameWorkspaceRoot: string | null = null;
	const activePptxRequests = new Set<string>();

	$: surfaceLabel = $i18n.t('Conversation');
	// The chat id continues to be the server-verified iframe path; no workspace/session path crosses
	// this browser boundary. DSH owns model selection after mount, so reactive
	// model echoes do not restart the runtime; locale still changes the document
	// because the embedded locale is a boot-time input.
	$: if (
		frameSource &&
		resolveDshSurfaceLocation(frameLocation, {
			apiBaseUrl: WEBUI_API_BASE_URL,
			chatId,
			modelId,
			locale
		}) !== frameLocation
	)
		void start();

	const start = () => {
		const request = ++generation;
		activePptxRequests.clear();
		const location = resolveDshSurfaceLocation(frameLocation, {
			apiBaseUrl: WEBUI_API_BASE_URL,
			chatId,
			modelId,
			locale
		});
		frameLocation = location;
		const surfaceUrl = location.url;
		if (startupTimer !== null) {
			clearTimeout(startupTimer);
			startupTimer = null;
		}
		if (startupHintTimer !== null) {
			clearTimeout(startupHintTimer);
			startupHintTimer = null;
		}
		phase = 'starting';
		frameSessionId = null;
		frameWorkspaceRoot = null;
		error = '';
		showStartupHint = false;
		// The iframe request is authenticated by the same-origin HttpOnly token
		// cookie.  Do not preflight the document with fetch(): that used to fetch
		// the complete DSH HTML once and then fetch it again for the iframe,
		// serialising Terminal route discovery and making a cold chat look stuck.
		// Keep one iframe node for the lifetime of this surface. Assigning the
		// same URL directly on retry reloads the document without destroying the
		// DSH session; ordinary Svelte updates therefore never remount the shell.
		if (frame !== null && frameSource === surfaceUrl) {
			frame.src = surfaceUrl;
		} else {
			frameSource = surfaceUrl;
		}
		phase = 'loading';
		// Let the native shell paint first. Only a genuinely cold start gets a
		// small status badge instead of a blocking full-surface overlay.
		startupHintTimer = setTimeout(() => {
			if (request === generation && phase === 'loading') showStartupHint = true;
		}, 700);
		startupTimer = setTimeout(() => {
			if (request !== generation || phase !== 'loading') return;
			error = $i18n.t('Conversation runtime is unavailable');
			phase = 'error';
		}, 30_000);
	};

	const handleFrameError = () => {
		if (phase !== 'loading' && phase !== 'starting') return;
		error = $i18n.t('Conversation runtime is unavailable');
		phase = 'error';
	};

	const handlePptxPreviewRequest = async (event: MessageEvent): Promise<boolean> => {
		const target = frame?.contentWindow ?? null;
		const request = dshPptxPreviewRequest(event, window.origin, target, {
			...(frameSessionId === null ? {} : { sessionId: frameSessionId }),
			...(frameWorkspaceRoot === null ? {} : { workspaceRoot: frameWorkspaceRoot })
		});
		if (request === null || target === null) return false;
		const requestGeneration = generation;
		const respond = (result: DshPptxPreviewResult) => {
			if (
				requestGeneration !== generation ||
				frame?.contentWindow !== target ||
				event.origin !== window.origin
			)
				return;
			target.postMessage(result, event.origin);
		};
		if (activePptxRequests.has(request.requestId)) return true;
		if (activePptxRequests.size >= 2) {
			respond({
				type: DSH_PPTX_PREVIEW_RESULT_MESSAGE,
				requestId: request.requestId,
				sessionId: request.sessionId,
				path: request.path,
				ok: false,
				code: 'busy'
			});
			return true;
		}
		activePptxRequests.add(request.requestId);
		try {
			const result = await renderDshPptxPreview(request, async (buffer) => {
				const { pptxToImages } = await import('$lib/utils/pptxToHtml');
				return pptxToImages(buffer);
			});
			respond(result);
		} finally {
			activePptxRequests.delete(request.requestId);
		}
		return true;
	};

	const handleMessage = (event: MessageEvent) => {
		if (event.data?.type === DSH_WORKSPACE_BOUND_MESSAGE) {
			const binding = dshWorkspaceBindingMessage(
				event,
				window.origin,
				frame?.contentWindow ?? null
			);
			if (binding !== null) {
				frameSessionId = binding.sessionId;
				frameWorkspaceRoot = binding.workspaceRoot;
			}
			return;
		}
		if (
			event.data?.type === DSH_PPTX_PREVIEW_REQUEST_MESSAGE &&
			event.origin === window.origin &&
			event.source === (frame?.contentWindow ?? null)
		) {
			void handlePptxPreviewRequest(event);
			return;
		}
		// The native DSH service emits this only after WangH has admitted the
		// prompt. Keep the source check tight: a chat iframe must not refresh a
		// different sidebar row through a forged window message.
		if (
			isDshFrameMessage(
				event,
				window.origin,
				frame?.contentWindow ?? null,
				DSH_PROMPT_ACCEPTED_MESSAGE
			)
		) {
			onPromptAccepted(typeof event.data.text === 'string' ? event.data.text : '');
			return;
		}
		if (!isDshReadyMessage(event, window.origin, frame?.contentWindow ?? null)) return;
		const readyData = event.data as { sessionId?: unknown; workspaceRoot?: unknown };
		frameSessionId = typeof readyData.sessionId === 'string' && readyData.sessionId.trim() !== ''
			? readyData.sessionId
			: null;
		frameWorkspaceRoot = typeof readyData.workspaceRoot === 'string' && readyData.workspaceRoot.trim() !== ''
			? readyData.workspaceRoot
			: null;
		if (phase === 'loading' || phase === 'starting') phase = 'ready';
		showStartupHint = false;
		if (startupHintTimer !== null) {
			clearTimeout(startupHintTimer);
			startupHintTimer = null;
		}
		if (startupTimer !== null) {
			clearTimeout(startupTimer);
			startupTimer = null;
		}
	};

	const handleOnline = () => {
		if (phase === 'error') void start();
	};

	onMount(() => {
		window.addEventListener('online', handleOnline);
		window.addEventListener('message', handleMessage);
		void start();
	});

	onDestroy(() => {
		generation += 1;
		frameSessionId = null;
		frameWorkspaceRoot = null;
		activePptxRequests.clear();
		if (startupTimer !== null) clearTimeout(startupTimer);
		if (startupHintTimer !== null) clearTimeout(startupHintTimer);
		window.removeEventListener('online', handleOnline);
		window.removeEventListener('message', handleMessage);
	});
</script>

<section class="dsh-surface" aria-label={surfaceLabel} data-dsh-surface="conversation">
	<div class="dsh-frame-seat">
		{#if frameSource}
			<iframe
				src={frameSource}
				title={surfaceLabel}
				data-dsh-conversation
				bind:this={frame}
				allow="clipboard-read; clipboard-write"
				referrerpolicy="same-origin"
				on:error={handleFrameError}
			></iframe>
		{/if}

		{#if (phase === 'starting' || phase === 'loading') && showStartupHint}
			<div class="surface-state surface-progress" role="status">
				<Spinner className="size-5" />
				<span>{$i18n.t('Loading conversation')}</span>
			</div>
		{:else if phase === 'error'}
			<div class="surface-state surface-error" role="alert">
				<p>{error}</p>
				<button type="button" on:click={() => void start()}>{$i18n.t('Retry')}</button>
			</div>
		{/if}
	</div>
</section>

<style>
	.dsh-surface {
		--dsh-shell-bg: var(--dsw-alias-bg-base, #fff);
		--dsh-shell-border: var(--dsw-alias-border-l2, rgb(0 0 0 / 0.1));
		--dsh-shell-text: var(--dsw-alias-label-primary, rgb(15 17 21));
		--dsh-shell-muted: var(--dsw-alias-label-tertiary, rgb(129 133 140));
		--dsh-shell-action: var(--dsw-alias-state-business-primary, rgb(65 118 230));
		height: 100%;
		min-height: 0;
		min-width: 0;
		position: relative;
		background: var(--dsh-shell-bg);
	}

	.dsh-frame-seat {
		height: 100%;
		min-height: 0;
		min-width: 0;
		position: relative;
		overflow: hidden;
	}

	iframe {
		display: block;
		width: 100%;
		height: 100%;
		border: 0;
		background: var(--dsh-shell-bg);
	}

	.surface-state {
		position: absolute;
		inset: 0;
		display: flex;
		align-items: center;
		justify-content: center;
		gap: 0.625rem;
		background: var(--dsh-shell-bg);
		color: var(--dsh-shell-muted);
		font-size: 0.8125rem;
	}

	.surface-progress {
		inset: 0.75rem 0.75rem auto auto;
		padding: 0.4rem 0.65rem;
		border: 1px solid var(--dsh-shell-border);
		border-radius: 0.5rem;
		background: color-mix(in srgb, var(--dsh-shell-bg) 90%, transparent);
		box-shadow: var(--dsw-shadow-lv2, 0 6px 18px rgb(15 17 21 / 0.08));
		justify-content: flex-start;
		pointer-events: none;
	}

	.surface-progress :global(svg) {
		width: 1rem;
		height: 1rem;
	}

	.surface-error {
		flex-direction: column;
		padding: 1.5rem;
		text-align: center;
	}
	.surface-error p {
		max-width: 30rem;
	}
	.surface-error button {
		color: var(--dsh-shell-action);
		font-weight: 500;
	}

	:global(.dark) .dsh-surface {
		--dsh-shell-bg: var(--dsw-alias-bg-base, rgb(21 21 23));
		--dsh-shell-border: var(--dsw-alias-border-l2, rgb(255 255 255 / 0.12));
		--dsh-shell-text: var(--dsw-alias-label-primary, rgb(249 250 251));
		--dsh-shell-muted: var(--dsw-alias-label-tertiary, rgb(173 178 184));
		--dsh-shell-action: var(--dsw-alias-state-business-primary, rgb(103 158 254));
	}
</style>
