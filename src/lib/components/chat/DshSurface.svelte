<script lang="ts">
	import { getContext, onDestroy, onMount } from 'svelte';
	import type { i18n as I18n } from 'i18next';
	import type { Writable } from 'svelte/store';

	import { WEBUI_API_BASE_URL } from '$lib/constants';
	import Spinner from '$lib/components/common/Spinner.svelte';
	import {
		DSH_CHAT_REBIND_MESSAGE,
		DSH_CHAT_REBOUND_MESSAGE,
		DSH_MODEL_SELECTED_MESSAGE,
		DSH_PROMPT_ACCEPTED_MESSAGE,
		DSH_PPTX_PREVIEW_REQUEST_MESSAGE,
		DSH_PPTX_PREVIEW_RESULT_MESSAGE,
		DSH_WORKSPACE_BOUND_MESSAGE,
		dshPptxPreviewRequest,
		dshModelSelectedMessage,
		dshWorkspaceBindingMessage,
		isDshFrameMessage,
		isDshReadyMessage,
		renderDshPptxPreview,
		resolveDshSurfaceLocation,
		parseDshWorkspaceBinding,
		type DshChatRebindRequest,
		type DshPptxPreviewResult,
		type DshSurfaceLocation
	} from '$lib/utils/dshSurface';

	export let chatId: string;
	export let modelId = '';
	export let projectId: number | null = null;
	export let locale = '';
	export let onPromptAccepted: (text: string) => void = () => {};
	export let onModelSelected: (modelId: string) => void = () => {};
	export let onWorkspaceBound: (binding: {
		sessionId: string;
		workspaceRoot: string;
		folderId?: string | null;
	}) => void = () => {};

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
	let boundChatId = '';
	let rebindTarget = '';
	let rebindRequestId = '';
	const activePptxRequests = new Set<string>();

	$: surfaceLabel = $i18n.t('Conversation');
	$: normalizedLocale = locale.toLowerCase().startsWith('zh') ? 'zh' : 'en';
	$: if (frameSource && frameLocation?.locale !== normalizedLocale) start();
	$: if (frameSource && phase === 'ready' && chatId !== boundChatId && chatId !== rebindTarget)
		void rebind();

	const clearStartupTimers = () => {
		if (startupTimer !== null) clearTimeout(startupTimer);
		if (startupHintTimer !== null) clearTimeout(startupHintTimer);
		startupTimer = null;
		startupHintTimer = null;
	};

	const armStartupTimers = (request: number) => {
		clearStartupTimers();
		showStartupHint = false;
		startupHintTimer = setTimeout(() => {
			if (request === generation && phase === 'loading') showStartupHint = true;
		}, 700);
		startupTimer = setTimeout(() => {
			if (request !== generation || phase !== 'loading') return;
			error = $i18n.t('Conversation runtime is unavailable');
			phase = 'error';
			rebindTarget = '';
		}, 30_000);
	};

	const markReady = () => {
		phase = 'ready';
		showStartupHint = false;
		clearStartupTimers();
	};

	const start = (force = false) => {
		const location = resolveDshSurfaceLocation(frameLocation, {
			apiBaseUrl: WEBUI_API_BASE_URL,
			chatId,
			modelId,
			projectId,
			locale
		});
		const surfaceUrl = location.url;
		if (!force && frameSource === surfaceUrl) {
			frameLocation = location;
			return;
		}

		const request = ++generation;
		activePptxRequests.clear();
		boundChatId = '';
		rebindTarget = '';
		rebindRequestId = '';
		frameLocation = location;
		phase = 'starting';
		frameSessionId = null;
		frameWorkspaceRoot = null;
		error = '';
		showStartupHint = false;
		if (force && frame !== null && frameSource === surfaceUrl) {
			frame.src = surfaceUrl;
		} else {
			frameSource = surfaceUrl;
		}
		phase = 'loading';
		armStartupTimers(request);
	};

	const rebind = async () => {
		const target = frame?.contentWindow;
		if (target === null || target === undefined || chatId === '') return;
		const request = ++generation;
		const targetChatId = chatId;
		rebindTarget = targetChatId;
		rebindRequestId = '';
		activePptxRequests.clear();
		phase = 'loading';
		error = '';
		armStartupTimers(request);
		const basePath = `${WEBUI_API_BASE_URL}/wanglab/dsh/chats/${encodeURIComponent(targetChatId)}`;
		const modelQuery = modelId ? `?model=${encodeURIComponent(modelId)}` : '';
		try {
			const response = await fetch(`${basePath}/_wangh/workspace${modelQuery}`, {
				credentials: 'same-origin',
				headers: { Accept: 'application/json' }
			});
			if (!response.ok) throw new Error(`HTTP ${response.status}`);
			const workspace = parseDshWorkspaceBinding(await response.json());
			if (workspace === null || workspace.chatId !== targetChatId) {
				throw new Error('Invalid workspace binding');
			}
			if (request !== generation || frame?.contentWindow !== target) return;
			const requestId = crypto.randomUUID();
			rebindRequestId = requestId;
			const message: DshChatRebindRequest = {
				type: DSH_CHAT_REBIND_MESSAGE,
				requestId,
				basePath,
				sessionId: workspace.sessionId,
				workspaceRoot: workspace.root,
				modelId,
				workspace
			};
			target.postMessage(message, window.origin);
		} catch {
			if (request !== generation) return;
			rebindTarget = '';
			error = $i18n.t('Conversation runtime is unavailable');
			phase = 'error';
			clearStartupTimers();
		}
	};

	const retry = () => {
		if (frameSource && boundChatId !== chatId) void rebind();
		else start(true);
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
		if (event.data?.type === DSH_MODEL_SELECTED_MESSAGE) {
			const selected = dshModelSelectedMessage(event, window.origin, frame?.contentWindow ?? null);
			if (selected !== null) onModelSelected(selected);
			return;
		}
		if (
			isDshFrameMessage(
				event,
				window.origin,
				frame?.contentWindow ?? null,
				DSH_CHAT_REBOUND_MESSAGE
			)
		) {
			const data = event.data as {
				requestId?: unknown;
				sessionId?: unknown;
				workspaceRoot?: unknown;
			};
			if (
				typeof data.requestId !== 'string' ||
				data.requestId !== rebindRequestId ||
				rebindTarget === '' ||
				typeof data.sessionId !== 'string' ||
				typeof data.workspaceRoot !== 'string'
			)
				return;
			boundChatId = rebindTarget;
			rebindTarget = '';
			rebindRequestId = '';
			frameSessionId = data.sessionId;
			frameWorkspaceRoot = data.workspaceRoot;
			frameLocation = resolveDshSurfaceLocation(null, {
				apiBaseUrl: WEBUI_API_BASE_URL,
				chatId: boundChatId,
				modelId,
				projectId,
				locale
			});
			markReady();
			return;
		}
		if (event.data?.type === DSH_WORKSPACE_BOUND_MESSAGE) {
			const binding = dshWorkspaceBindingMessage(
				event,
				window.origin,
				frame?.contentWindow ?? null
			);
			if (binding !== null) {
				frameSessionId = binding.sessionId;
				frameWorkspaceRoot = binding.workspaceRoot;
				onWorkspaceBound(binding);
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
		frameSessionId =
			typeof readyData.sessionId === 'string' && readyData.sessionId.trim() !== ''
				? readyData.sessionId
				: null;
		frameWorkspaceRoot =
			typeof readyData.workspaceRoot === 'string' && readyData.workspaceRoot.trim() !== ''
				? readyData.workspaceRoot
				: null;
		boundChatId = frameLocation?.chatId ?? chatId;
		markReady();
	};

	const handleOnline = () => {
		if (phase === 'error') retry();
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
		clearStartupTimers();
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
				<button type="button" on:click={retry}>{$i18n.t('Retry')}</button>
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
