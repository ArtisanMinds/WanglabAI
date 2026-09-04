<script lang="ts">
	import { getContext, onDestroy, onMount } from 'svelte';
	import type { i18n as I18n } from 'i18next';
	import type { Writable } from 'svelte/store';

	import { WEBUI_API_BASE_URL } from '$lib/constants';
	import Spinner from '$lib/components/common/Spinner.svelte';
	import {
		DSH_CHAT_REBIND_MESSAGE,
		DSH_CHAT_REBOUND_MESSAGE,
		DSH_CHAT_TITLE_MESSAGE,
		DSH_DOCX_PREVIEW_REQUEST_MESSAGE,
		DSH_DOCX_PREVIEW_RESULT_MESSAGE,
		DSH_MODEL_SELECTED_MESSAGE,
		DSH_OPEN_PANEL_MESSAGE,
		DSH_PROMPT_ACCEPTED_MESSAGE,
		DSH_PPTX_PREVIEW_REQUEST_MESSAGE,
		DSH_PPTX_PREVIEW_RESULT_MESSAGE,
		DSH_WORKSPACE_BOUND_MESSAGE,
		dshDocxPreviewRequest,
		dshPptxPreviewRequest,
		dshModelSelectedMessage,
		dshWorkspaceBindingMessage,
		isDshFrameMessage,
		isDshReadyMessage,
		renderDshPptxPreview,
		resolveDshSurfaceLocation,
		parseDshWorkspaceBinding,
		renderDshDocxPreview,
		type DshChatRebindRequest,
		type DshDocxPreviewResult,
		type DshPptxPreviewResult,
		type DshPanel,
		type DshSurfaceLocation,
		type DshWorkspaceBinding
	} from '$lib/utils/dshSurface';

	export let chatId: string;
	export let modelId = '';
	export let chatTitle = '';
	export let projectId: number | null = null;
	export let folderId: string | null = null;
	export let locale = '';
	export let preparedWorkspace: DshWorkspaceBinding | null = null;
	/** Returns true when the host materialized a browser draft into a chat row. */
	export let onPromptAccepted: (text: string) => boolean | void = () => {};
	export let onModelSelected: (modelId: string) => void = () => {};
	export let onReady: () => void = () => {};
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
	let frameFolderId: string | null = null;
	let boundChatId = '';
	let boundTargetKey = '';
	let rebindTarget = '';
	let rebindTargetKey = '';
	let rebindRequestId = '';
	let rebindSessionId = '';
	let rebindWorkspaceRoot = '';
	let rebindFolderId: string | null = null;
	let pendingWorkspaceBinding: DshWorkspaceBinding | null = null;
	let rebindController: AbortController | null = null;
	let frameStartTargetKey = '';
	let targetWorkspace: DshWorkspaceBinding | undefined;
	let pendingPanel: DshPanel | null = null;
	const activePreviewRequests = new Set<string>();

	$: surfaceLabel = $i18n.t('Conversation');
	$: normalizedLocale = locale.toLowerCase().startsWith('zh') ? 'zh' : 'en';
	$: targetKey = chatId;
	$: targetWorkspace = preparedWorkspace?.chatId === chatId ? preparedWorkspace : undefined;
	// The document is keyed by locale only. A chat or workspace change is a
	// session retarget and must use the resident runtime below instead of
	// rebuilding the iframe and its plugin graph.
	$: if (frameSource && frameLocation?.locale !== normalizedLocale) start();
	$: if (
		frameSource &&
		(phase === 'ready' || rebindTargetKey !== '') &&
		targetKey !== boundTargetKey &&
		targetKey !== rebindTargetKey
	)
		void rebind(targetWorkspace);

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
		if (pendingPanel !== null) {
			const panel = pendingPanel;
			pendingPanel = null;
			openPanel(panel);
		}
		onReady();
	};

	export const openPanel = (panel: DshPanel) => {
		const target = frame?.contentWindow;
		if (phase !== 'ready' || target === null || target === undefined) {
			pendingPanel = panel;
			return;
		}
		target.postMessage({ type: DSH_OPEN_PANEL_MESSAGE, panel }, window.origin);
	};

	const publishChatTitle = (title: string) => {
		const target = frame?.contentWindow;
		if (phase !== 'ready' || target === null || target === undefined || frameSessionId === null)
			return;
		target.postMessage(
			{
				type: DSH_CHAT_TITLE_MESSAGE,
				sessionId: frameSessionId,
				title: title.trim() || null
			},
			window.origin
		);
	};

	$: if (phase === 'ready' && frameSessionId !== null) publishChatTitle(chatTitle);

	const start = (force = false) => {
		const location = resolveDshSurfaceLocation(force ? null : frameLocation, {
			apiBaseUrl: WEBUI_API_BASE_URL,
			chatId,
			modelId,
			projectId,
			folderId,
			locale
		});
		const surfaceUrl = location.url;
		if (!force && frameSource === surfaceUrl) {
			frameLocation = location;
			return;
		}

		const request = ++generation;
		rebindController?.abort();
		rebindController = null;
		activePreviewRequests.clear();
		boundChatId = '';
		boundTargetKey = '';
		rebindTarget = '';
		rebindTargetKey = '';
		rebindRequestId = '';
		rebindSessionId = '';
		rebindWorkspaceRoot = '';
		rebindFolderId = null;
		pendingWorkspaceBinding = null;
		pendingPanel = null;
		frameStartTargetKey = targetKey;
		frameLocation = location;
		phase = 'starting';
		frameSessionId = null;
		frameWorkspaceRoot = null;
		frameFolderId = null;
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

	const rebind = async (providedWorkspace?: DshWorkspaceBinding) => {
		const target = frame?.contentWindow;
		if (target === null || target === undefined || chatId === '') return;
		const request = ++generation;
		rebindController?.abort();
		const controller = new AbortController();
		rebindController = controller;
		const targetChatId = chatId;
		const targetModelId = modelId;
		const targetProjectId = projectId;
		const targetFolderId = folderId;
		const targetKey = targetChatId;
		rebindTarget = targetChatId;
		rebindTargetKey = targetKey;
		rebindRequestId = '';
		rebindSessionId = '';
		rebindWorkspaceRoot = '';
		rebindFolderId = null;
		activePreviewRequests.clear();
		phase = 'loading';
		error = '';
		armStartupTimers(request);
		const basePath = `${WEBUI_API_BASE_URL}/wanglab/dsh/chats/${encodeURIComponent(targetChatId)}`;
		const query = new URLSearchParams();
		if (targetModelId) query.set('model', targetModelId);
		if (targetProjectId !== null) query.set('projectId', String(targetProjectId));
		if (targetFolderId) query.set('folderId', targetFolderId);
		const workspaceUrl = `${basePath}/_wangh/workspace${query.size > 0 ? `?${query}` : ''}`;
		try {
			let workspace = providedWorkspace;
			if (workspace === undefined) {
				const response = await fetch(workspaceUrl, {
					credentials: 'same-origin',
					headers: { Accept: 'application/json' },
					signal: controller.signal
				});
				if (!response.ok) throw new Error(`HTTP ${response.status}`);
				workspace = parseDshWorkspaceBinding(await response.json()) ?? undefined;
			}
			if (workspace === undefined || workspace.chatId !== targetChatId) {
				throw new Error('Invalid workspace binding');
			}
			if (request !== generation || frame?.contentWindow !== target) return;
			const requestId = crypto.randomUUID();
			rebindRequestId = requestId;
			rebindSessionId = workspace.sessionId;
			rebindWorkspaceRoot = workspace.root;
			rebindFolderId = workspace.folderId ?? null;
			const message: DshChatRebindRequest = {
				type: DSH_CHAT_REBIND_MESSAGE,
				requestId,
				basePath,
				sessionId: workspace.sessionId,
				workspaceRoot: workspace.root,
				modelId: targetModelId,
				chatTitle: chatTitle.trim() || null,
				workspace
			};
			target.postMessage(message, window.origin);
		} catch {
			if (request !== generation) return;
			rebindTarget = '';
			rebindTargetKey = '';
			error = $i18n.t('Conversation runtime is unavailable');
			phase = 'error';
			clearStartupTimers();
		} finally {
			if (rebindController === controller) rebindController = null;
		}
	};

	const retry = () => {
		if (frameSource && frameSessionId !== null && boundTargetKey !== targetKey) void rebind();
		else start(true);
	};

	const handleFrameError = () => {
		if (phase !== 'loading' && phase !== 'starting') return;
		error = $i18n.t('Conversation runtime is unavailable');
		phase = 'error';
	};

	const handleHostWorkspaceBound = (event: Event) => {
		const binding = parseDshWorkspaceBinding((event as CustomEvent<unknown>).detail);
		if (binding === null || binding.chatId !== chatId) return;
		const sameFrameBinding =
			binding.sessionId === frameSessionId &&
			binding.root === frameWorkspaceRoot &&
			(binding.folderId ?? null) === frameFolderId;
		if (sameFrameBinding) return;
		// A host binding can arrive while the resident document is still loading
		// or while an older rebind is waiting for its ACK. Keep the newest binding
		// and apply it after the current lifecycle point instead of losing it.
		if (phase !== 'ready' || rebindTargetKey !== '') {
			pendingWorkspaceBinding = binding;
			return;
		}
		void rebind(binding);
	};

	const applyPendingWorkspaceBinding = () => {
		const pending = pendingWorkspaceBinding;
		pendingWorkspaceBinding = null;
		if (pending === null || pending.chatId !== chatId) return;
		if (
			pending.sessionId === frameSessionId &&
			pending.root === frameWorkspaceRoot &&
			(pending.folderId ?? null) === frameFolderId
		)
			return;
		void rebind(pending);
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
		if (activePreviewRequests.has(request.requestId)) return true;
		if (activePreviewRequests.size >= 2) {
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
		activePreviewRequests.add(request.requestId);
		try {
			const result = await renderDshPptxPreview(request, async (buffer) => {
				const { pptxToImages } = await import('$lib/utils/pptxToHtml');
				return pptxToImages(buffer);
			});
			respond(result);
		} finally {
			activePreviewRequests.delete(request.requestId);
		}
		return true;
	};

	const handleDocxPreviewRequest = async (event: MessageEvent): Promise<boolean> => {
		const target = frame?.contentWindow ?? null;
		const request = dshDocxPreviewRequest(event, window.origin, target, {
			...(frameSessionId === null ? {} : { sessionId: frameSessionId }),
			...(frameWorkspaceRoot === null ? {} : { workspaceRoot: frameWorkspaceRoot })
		});
		if (request === null || target === null) return false;
		const requestGeneration = generation;
		const respond = (result: DshDocxPreviewResult) => {
			if (
				requestGeneration !== generation ||
				frame?.contentWindow !== target ||
				event.origin !== window.origin
			)
				return;
			target.postMessage(result, event.origin);
		};
		if (activePreviewRequests.has(request.requestId)) return true;
		if (activePreviewRequests.size >= 2) {
			respond({
				type: DSH_DOCX_PREVIEW_RESULT_MESSAGE,
				requestId: request.requestId,
				sessionId: request.sessionId,
				path: request.path,
				ok: false,
				code: 'busy'
			});
			return true;
		}
		activePreviewRequests.add(request.requestId);
		try {
			const result = await renderDshDocxPreview(request, async (buffer) => {
				const [mammoth, { default: DOMPurify }] = await Promise.all([
					import('mammoth'),
					import('dompurify')
				]);
				const document = await mammoth.convertToHtml({ arrayBuffer: buffer });
				return DOMPurify.sanitize(document.value);
			});
			respond(result);
		} finally {
			activePreviewRequests.delete(request.requestId);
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
				error?: unknown;
			};
			if (data.requestId === rebindRequestId && typeof data.error === 'string') {
				rebindTarget = '';
				rebindTargetKey = '';
				rebindRequestId = '';
				rebindFolderId = null;
				pendingWorkspaceBinding = null;
				error = $i18n.t('Conversation runtime is unavailable');
				phase = 'error';
				clearStartupTimers();
				console.error('DSH conversation rebind failed:', data.error);
				return;
			}
			if (
				typeof data.requestId !== 'string' ||
				data.requestId !== rebindRequestId ||
				rebindTarget === '' ||
				typeof data.sessionId !== 'string' ||
				typeof data.workspaceRoot !== 'string' ||
				data.sessionId !== rebindSessionId ||
				data.workspaceRoot !== rebindWorkspaceRoot
			)
				return;
			boundChatId = rebindTarget;
			boundTargetKey = rebindTargetKey;
			rebindTarget = '';
			rebindTargetKey = '';
			rebindRequestId = '';
			frameSessionId = data.sessionId;
			frameWorkspaceRoot = data.workspaceRoot;
			frameFolderId = rebindFolderId;
			rebindFolderId = null;
			frameLocation = resolveDshSurfaceLocation(frameLocation, {
				apiBaseUrl: WEBUI_API_BASE_URL,
				chatId: boundChatId,
				modelId,
				projectId,
				folderId,
				locale
			});
			markReady();
			const pending = pendingWorkspaceBinding;
			pendingWorkspaceBinding = null;
			if (
				pending !== null &&
				(pending.sessionId !== frameSessionId ||
					pending.root !== frameWorkspaceRoot ||
					(pending.folderId ?? null) !== frameFolderId)
			) {
				void rebind(pending);
			}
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
				frameFolderId = binding.folderId ?? null;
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
		if (
			event.data?.type === DSH_DOCX_PREVIEW_REQUEST_MESSAGE &&
			event.origin === window.origin &&
			event.source === (frame?.contentWindow ?? null)
		) {
			void handleDocxPreviewRequest(event);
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
			const materialized = onPromptAccepted(
				typeof event.data.text === 'string' ? event.data.text : ''
			);
			// The draft keeps the same id, so the normal chat-id reactive rebind does
			// not fire after OpenWebUI creates its sidebar row. Reuse this document
			// and pull the now-materialized server binding once.
			if (materialized === true) void rebind();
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
		frameFolderId = folderId ?? null;
		boundChatId = frameLocation?.chatId ?? chatId;
		boundTargetKey = frameStartTargetKey || targetKey;
		markReady();
		applyPendingWorkspaceBinding();
		if (boundTargetKey !== targetKey) void rebind();
	};

	const handleOnline = () => {
		if (phase === 'error') retry();
	};

	onMount(() => {
		window.addEventListener('online', handleOnline);
		window.addEventListener('message', handleMessage);
		window.addEventListener('wangh:workspace-bound', handleHostWorkspaceBound);
		void start();
	});

	onDestroy(() => {
		generation += 1;
		rebindController?.abort();
		rebindController = null;
		frameSessionId = null;
		frameWorkspaceRoot = null;
		frameFolderId = null;
		pendingWorkspaceBinding = null;
		activePreviewRequests.clear();
		clearStartupTimers();
		window.removeEventListener('online', handleOnline);
		window.removeEventListener('message', handleMessage);
		window.removeEventListener('wangh:workspace-bound', handleHostWorkspaceBound);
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
