<script lang="ts">
	import { OfficePreviewCache } from '$lib/utils/officePreviewCache';
	import type { DshDocxPreviewContent } from '$lib/utils/dshSurface';
	import { getContext, onDestroy, onMount } from 'svelte';
	import { matchShortcut } from '$lib/shortcuts';
	import type { i18n as I18n } from 'i18next';
	import type { Writable } from 'svelte/store';

	import {
		PASTED_TEXT_CHARACTER_LIMIT,
		WEBUI_API_BASE_URL,
		WEBUI_BASE_URL,
		WEBUI_BUILD_HASH
	} from '$lib/constants';
	import { settings, theme, showSkillMarket, showSettings, folders } from '$lib/stores';
	import { wanghProjectIdFromFolder } from '$lib/utils/wangh';
	import { folderTree } from '$lib/utils/folderTree';
	import { toast } from 'svelte-sonner';
	import Spinner from '$lib/components/common/Spinner.svelte';
	import FullAccessConfirmation from './FullAccessConfirmation.svelte';
	import type { SkillDraftRequest } from '$lib/utils/skill-market';
	import { normalizeTextScale } from '$lib/utils/text-scale';
	import { saveUISettings } from '$lib/utils/uiSettings';
	import { freezeDuringSidebarResize } from '$lib/utils/iframeResize';
	import {
		DSH_CHAT_REBIND_MESSAGE,
		DSH_CHAT_REBOUND_MESSAGE,
		DSH_CHAT_TITLE_MESSAGE,
		DSH_CHAT_FORKED_MESSAGE,
		DSH_CREATE_FOLDER_MESSAGE,
		DSH_DOCX_PREVIEW_REQUEST_MESSAGE,
		DSH_DOCX_PREVIEW_RESULT_MESSAGE,
		DSH_MODEL_SELECTED_MESSAGE,
		DSH_OPEN_PANEL_MESSAGE,
		DSH_PROMPT_ACCEPTED_MESSAGE,
		DSH_PPTX_PREVIEW_REQUEST_MESSAGE,
		DSH_PPTX_PREVIEW_RESULT_MESSAGE,
		DSH_WORKSPACE_BOUND_MESSAGE,
		dshDocxPreviewRequest,
		dshChatForkedMessage,
		dshPptxPreviewRequest,
		dshModelSelectedMessage,
		dshWorkspaceBindingMessage,
		dshRuntimeStateMessage,
		isDshFrameMessage,
		isDshCreateFolderMessage,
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
	export let navigationPending = false;
	export let modelId = '';
	export let isImageModel = false;
	export let workspaceBinding: DshWorkspaceBinding | null = null;
	export let chatTitle = '';
	export let projectId: number | null = null;
	export let folderId: string | null = null;
	export let locale = '';
	export let backgroundImageUrl = '';
	/** Returns true when the host materialized a browser draft into a chat row. */
	export let onPromptAccepted: (text: string) => boolean | void = () => {};
	export let onModelSelected: (modelId: string) => void = () => {};
	export let onReady: () => void = () => {};
	export let onChatForked: (chatId: string) => void = () => {};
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
	let errorAction: 'retry' | 'refresh' | 'signin' = 'retry';
	let generation = 0;
	let runtimeCheckGeneration: number | null = null;
	let startupTimer: ReturnType<typeof setTimeout> | null = null;
	let startupHintTimer: ReturnType<typeof setTimeout> | null = null;
	let frame: HTMLIFrameElement | null = null;
	let frameLocation: DshSurfaceLocation | null = null;
	let frameSessionId: string | null = null;
	let frameWorkspaceRoot: string | null = null;
	let frameFolderId: string | null = null;
	let frameRuntime: ReturnType<typeof dshRuntimeStateMessage> = null;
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
	let pendingPanel: DshPanel | null = null;
	let pendingSkillUse: (SkillDraftRequest & { chatId: string }) | null = null;
	const activePreviewRequests = new Set<string>();
	const docxPreviewCache = new OfficePreviewCache<DshDocxPreviewContent>(
		(value) =>
			value.html.length * 2 + value.images.reduce((sum, image) => sum + image.buffer.byteLength, 0)
	);
	const pptxPreviewCache = new OfficePreviewCache<{
		images: string[];
		width: number;
		height: number;
	}>((value) => value.images.reduce((sum, image) => sum + image.length * 2, 0));
	let ImagePreview: typeof import('$lib/components/common/ImagePreview.svelte').default;
	let previewImageSource = '';
	let previewImageAlt = '';
	let showImagePreview = false;
	let FileItemModal: typeof import('$lib/components/common/FileItemModal.svelte').default;
	let previewFileItem: { id: string; type: string; name: string } | null = null;
	let showFilePreview = false;
	let showPermissionConfirm = false;
	let permissionConfirmation: {
		requestId: string;
		sessionId: string;
		chatId: string;
		target: Window;
	} | null = null;

	const finishPermissionConfirmation = (confirmed: boolean) => {
		const request = permissionConfirmation;
		permissionConfirmation = null;
		showPermissionConfirm = false;
		if (!request) return;
		request.target.postMessage(
			{
				type: 'wangh:dsh:full-access-result',
				requestId: request.requestId,
				sessionId: request.sessionId,
				confirmed:
					confirmed &&
					!navigationPending &&
					!rebindRequestId &&
					phase === 'ready' &&
					request.chatId === chatId &&
					request.sessionId === frameSessionId
			},
			window.origin
		);
	};

	$: if (
		permissionConfirmation &&
		(navigationPending ||
			rebindRequestId ||
			phase !== 'ready' ||
			permissionConfirmation.chatId !== chatId ||
			permissionConfirmation.sessionId !== frameSessionId)
	) {
		finishPermissionConfirmation(false);
	}

	const previewFile = async (id: string) => {
		try {
			FileItemModal ??= (await import('$lib/components/common/FileItemModal.svelte')).default;
			previewFileItem = { id, type: 'file', name: $i18n.t('File') };
			showFilePreview = true;
		} catch {
			toast.error($i18n.t('Failed to load file'));
		}
	};

	const previewImage = async (src: string, alt: string) => {
		previewImageSource = src;
		previewImageAlt = alt;
		ImagePreview ??= (await import('$lib/components/common/ImagePreview.svelte')).default;
		showImagePreview = true;
	};

	$: surfaceLabel = $i18n.t('Conversation');
	$: normalizedLocale = locale.toLowerCase().startsWith('zh') ? 'zh' : 'en';
	$: targetKey = chatId;
	$: transitioning =
		navigationPending ||
		phase === 'starting' ||
		phase === 'loading' ||
		(phase === 'ready' && boundChatId !== chatId);
	// The document is keyed by locale only. A chat or workspace change is a
	// session retarget and must use the resident runtime below instead of
	// rebuilding the iframe and its plugin graph.
	$: if (frameSource && frameLocation?.locale !== normalizedLocale) start();
	$: if (
		frameSource &&
		(phase === 'ready' || phase === 'error' || rebindTargetKey !== '') &&
		targetKey !== (rebindTargetKey || boundTargetKey || frameStartTargetKey)
	) {
		if (frameSessionId !== null) void rebind();
		else if (phase === 'error') start(true);
	}

	const clearStartupTimers = () => {
		if (startupTimer !== null) clearTimeout(startupTimer);
		if (startupHintTimer !== null) clearTimeout(startupHintTimer);
		startupTimer = null;
		startupHintTimer = null;
	};
	const hasFatalError = () => phase === 'error' && errorAction !== 'retry';
	const failSurface = (message: string, action: typeof errorAction = 'retry') => {
		if (action === 'retry' && hasFatalError()) return;
		error = message;
		errorAction = action;
		phase = 'error';
		rebindTarget = '';
		clearStartupTimers();
	};

	const checkRuntime = async (request: number) => {
		if (runtimeCheckGeneration === request) return;
		runtimeCheckGeneration = request;
		try {
			const [authResult, versionResult] = await Promise.allSettled([
				fetch(`${WEBUI_API_BASE_URL}/auths/`, {
					credentials: 'same-origin',
					cache: 'no-store',
					signal: AbortSignal.timeout(5000),
					headers: { Authorization: `Bearer ${localStorage.token}` }
				}),
				fetch(`${WEBUI_BASE_URL}/api/version`, {
					cache: 'no-store',
					signal: AbortSignal.timeout(5000)
				})
			]);
			if (request !== generation) return;
			const auth = authResult.status === 'fulfilled' ? authResult.value : null;
			const version = versionResult.status === 'fulfilled' ? versionResult.value : null;
			if (auth?.status === 401 || auth?.status === 403) {
				failSurface($i18n.t('Your session has expired. Sign in again.'), 'signin');
				return;
			}
			if (!auth?.ok || !version?.ok) {
				if (phase !== 'ready') failSurface($i18n.t('Conversation runtime is unavailable'));
				return;
			}
			const release = await version.json();
			if (request === generation && release.build_hash && release.build_hash !== WEBUI_BUILD_HASH) {
				failSurface($i18n.t('The service has been updated. Refresh this page.'), 'refresh');
			}
		} catch {
			if (request === generation && phase !== 'ready') {
				failSurface($i18n.t('Conversation runtime is unavailable'));
			}
		} finally {
			if (runtimeCheckGeneration === request) runtimeCheckGeneration = null;
		}
	};

	const armStartupTimers = (request: number) => {
		clearStartupTimers();
		startupHintTimer = setTimeout(() => {
			if (request === generation && phase === 'loading') {
				void checkRuntime(request);
			}
		}, 700);
		startupTimer = setTimeout(() => {
			if (request !== generation || phase !== 'loading') return;
			failSurface($i18n.t('Conversation runtime is unavailable'));
		}, 30_000);
	};

	const markReady = () => {
		if (hasFatalError()) return;
		phase = 'ready';
		clearStartupTimers();
		flushSkillUse();
		if (pendingPanel !== null) {
			const panel = pendingPanel;
			pendingPanel = null;
			openPanel(panel);
		}
		onReady();
	};

	const finishStartup = () => {
		if (hasFatalError()) return;
		if (frameSessionId === null || frameRuntime?.sessionId !== frameSessionId) return;
		if (!frameRuntime.ready) {
			console.error('DSH conversation initialization failed:', frameRuntime.error);
			failSurface($i18n.t('Conversation runtime is unavailable'));
			return;
		}
		markReady();
		applyPendingWorkspaceBinding();
		if (boundTargetKey !== targetKey) void rebind();
	};

	export const hasError = () => phase === 'error';

	const flushSkillUse = () => {
		if (
			!pendingSkillUse ||
			phase !== 'ready' ||
			!frame?.contentWindow ||
			boundChatId !== pendingSkillUse.chatId ||
			chatId !== pendingSkillUse.chatId
		)
			return;
		const { skillId, prompt, requestId } = pendingSkillUse;
		pendingSkillUse = null;
		frame.contentWindow.postMessage(
			{
				type: 'wangh:dsh:market-use',
				sessionId: frameSessionId,
				skillId,
				prompt,
				requestId,
				newWorkDraft: true
			},
			window.origin
		);
	};

	export const useSkillInDraft = (request: SkillDraftRequest & { chatId: string }) => {
		pendingSkillUse = request;
		flushSkillUse();
	};
	$: if (phase === 'error' && pendingSkillUse) {
		const { requestId } = pendingSkillUse;
		pendingSkillUse = null;
		window.dispatchEvent(
			new CustomEvent('wangh:skill-market-use-result', {
				detail: { requestId, ok: false, error }
			})
		);
	}

	export const openPanel = (panel: DshPanel) => {
		const target = frame?.contentWindow;
		if (phase !== 'ready' || target === null || target === undefined) {
			pendingPanel = panel;
			return;
		}
		target.postMessage({ type: DSH_OPEN_PANEL_MESSAGE, panel }, window.origin);
	};

	export const resetWorkspace = () => {
		pendingPanel = null;
		pendingWorkspaceBinding = null;
		if (frameSessionId === null) return;
		frame?.contentWindow?.postMessage(
			{
				type: 'wangh:dsh:reset-workspace',
				chatId: boundChatId,
				sessionId: frameSessionId
			},
			window.origin
		);
	};

	const publishFolders = (items: typeof $folders) => {
		frame?.contentWindow?.postMessage(
			{
				type: 'wangh:dsh:folder-catalog',
				chatId,
				sessionId: frameSessionId,
				folders: folderTree(items, $i18n.language).map(({ folder, path }) => ({
					id: folder.id,
					name: folder.name,
					parentId: folder.parent_id ?? null,
					projectId: wanghProjectIdFromFolder(folder),
					root: folder.meta?.workspace_root,
					label: path.join(' / ')
				}))
			},
			window.origin
		);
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

	const publishPreferences = (
		selectedTheme: string,
		preferences: typeof $settings,
		background: string
	) => {
		frame?.contentWindow?.postMessage(
			{
				type: 'wangh:dsh:preferences',
				theme: selectedTheme,
				textScale: normalizeTextScale(preferences?.textScale),
				ctrlEnterToSend: preferences?.ctrlEnterToSend ?? false,
				largeTextAsFile: preferences?.largeTextAsFile ?? true,
				pastedTextCharacterLimit:
					preferences?.pastedTextCharacterLimit ?? PASTED_TEXT_CHARACTER_LIMIT,
				busyEnterBehavior: preferences?.busyEnterBehavior ?? 'queue',
				transcriptView: preferences?.transcriptView ?? 'normal',
				wrapCodeBlocks: preferences?.wrapCodeBlocks ?? false,
				collapseCodeBlocks: preferences?.collapseCodeBlocks ?? false,
				renderCodeBlocks: preferences?.renderCodeBlocks ?? false,
				expandDetails: preferences?.expandDetails ?? false,
				pinnedModels: preferences?.pinnedModels ?? [],
				modelOrder: preferences?.modelOrder ?? [],
				backgroundImageUrl: background
			},
			window.origin
		);
	};

	$: if (phase === 'ready' && frameSessionId !== null) publishChatTitle(chatTitle);
	$: if (phase === 'ready') publishPreferences($theme, $settings, backgroundImageUrl);
	$: if (phase === 'ready' && frameSessionId !== null && boundChatId === chatId)
		publishFolders($folders);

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
		docxPreviewCache.clear();
		pptxPreviewCache.clear();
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
		errorAction = 'retry';
		frameSessionId = null;
		frameRuntime = null;
		frameWorkspaceRoot = null;
		frameFolderId = null;
		error = '';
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
		docxPreviewCache.clear();
		pptxPreviewCache.clear();
		phase = 'loading';
		error = '';
		errorAction = 'retry';
		armStartupTimers(request);
		const basePath = `${WEBUI_API_BASE_URL}/wanglab/dsh/chats/${encodeURIComponent(targetChatId)}`;
		const query = new URLSearchParams();
		if (targetModelId) query.set('model', targetModelId);
		if (targetProjectId !== null) query.set('projectId', String(targetProjectId));
		if (targetFolderId) query.set('folderId', targetFolderId);
		const workspaceUrl = `${basePath}/_wangh/workspace${query.size > 0 ? `?${query}` : ''}`;
		try {
			let workspace =
				providedWorkspace ??
				(workspaceBinding?.chatId === targetChatId ? workspaceBinding : undefined);
			if (workspace === undefined) {
				const response = await fetch(workspaceUrl, {
					credentials: 'same-origin',
					headers: { Accept: 'application/json' },
					signal: controller.signal
				});
				if (request !== generation) return;
				if (response.status === 401 || response.status === 403) {
					failSurface($i18n.t('Your session has expired. Sign in again.'), 'signin');
					return;
				}
				if (!response.ok) throw new Error(`HTTP ${response.status}`);
				workspace = parseDshWorkspaceBinding(await response.json()) ?? undefined;
			}
			if (workspace === undefined || workspace.chatId !== targetChatId) {
				throw new Error('Invalid workspace binding');
			}
			if (request !== generation || frame?.contentWindow !== target || hasFatalError()) return;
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
				isImageModel,
				chatTitle: chatTitle.trim() || null,
				workspace
			};
			target.postMessage(message, window.origin);
		} catch {
			if (request !== generation) return;
			// Retain the failed target so a new navigation can leave it without retrying it.
			failSurface($i18n.t('Conversation runtime is unavailable'));
		} finally {
			if (rebindController === controller) rebindController = null;
		}
	};

	const retry = () => {
		if (errorAction === 'refresh') {
			window.location.reload();
			return;
		}
		if (errorAction === 'signin') {
			localStorage.removeItem('token');
			window.location.assign('/auth');
			return;
		}
		if (frameSource && frameSessionId !== null) void rebind();
		else start(true);
	};

	const handleFrameError = () => {
		if (phase !== 'loading' && phase !== 'starting') return;
		failSurface($i18n.t('Conversation runtime is unavailable'));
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
				return pptxPreviewCache.read(
					[request.sessionId, request.workspaceRoot, request.path, request.attachmentId ?? ''],
					buffer,
					pptxToImages
				);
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
			// Structured clone leaves cached image buffers intact for later previews.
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
				const { convertDocxPreview } = await import('$lib/utils/docxPreview');
				return docxPreviewCache.read(
					[request.sessionId, request.workspaceRoot, request.path, request.attachmentId ?? ''],
					buffer,
					convertDocxPreview
				);
			});
			respond(result);
		} finally {
			activePreviewRequests.delete(request.requestId);
		}
		return true;
	};

	const handleMessage = (event: MessageEvent) => {
		if (
			event.origin === window.origin &&
			event.source === frame?.contentWindow &&
			(event.data?.type === 'wangh:dsh:full-access-request' ||
				event.data?.type === 'wangh:dsh:full-access-cancel')
		) {
			const { requestId, sessionId, type } = event.data;
			if (typeof requestId !== 'string' || requestId.length > 128 || typeof sessionId !== 'string')
				return;
			if (type === 'wangh:dsh:full-access-cancel') {
				if (
					permissionConfirmation?.requestId === requestId &&
					permissionConfirmation.sessionId === sessionId
				) {
					finishPermissionConfirmation(false);
				}
				return;
			}
			finishPermissionConfirmation(false);
			permissionConfirmation = { requestId, sessionId, chatId, target: event.source as Window };
			if (
				navigationPending ||
				rebindRequestId ||
				phase !== 'ready' ||
				sessionId !== frameSessionId
			) {
				finishPermissionConfirmation(false);
			} else showPermissionConfirm = true;
			return;
		}
		if (
			event.origin === window.origin &&
			event.source === frame?.contentWindow &&
			event.data?.type === 'wangh:dsh:code-wrap' &&
			typeof event.data.wrapCodeBlocks === 'boolean'
		) {
			void saveUISettings({ wrapCodeBlocks: event.data.wrapCodeBlocks }).then((ok) => {
				if (!ok) toast.error($i18n.t('Failed to update settings'));
				publishPreferences($theme, $settings, backgroundImageUrl);
			});
			return;
		}
		if (event.data?.type === DSH_CREATE_FOLDER_MESSAGE) {
			if (
				!navigationPending &&
				!rebindRequestId &&
				phase === 'ready' &&
				isDshCreateFolderMessage(
					event,
					window.origin,
					frame?.contentWindow ?? null,
					boundChatId,
					frameSessionId
				)
			) {
				window.dispatchEvent(new CustomEvent('wangh:create-folder'));
			}
			return;
		}
		if (
			event.origin === window.origin &&
			event.source === frame?.contentWindow &&
			event.data?.type === 'wangh:dsh:file-preview'
		) {
			const match =
				typeof event.data.src === 'string'
					? /^\/api\/v1\/files\/([a-zA-Z0-9_-]+)\/content$/.exec(event.data.src)
					: null;
			if (match) void previewFile(match[1]);
			return;
		}
		if (
			event.origin === window.origin &&
			event.source === frame?.contentWindow &&
			event.data?.type === 'wangh:dsh:image-preview'
		) {
			const { src, alt } = event.data;
			if (typeof src === 'string' && /^\/api\/v1\/files\/[a-zA-Z0-9_-]+\/content$/.test(src)) {
				void previewImage(src, typeof alt === 'string' ? alt : '');
			}
			return;
		}
		if (
			event.origin === window.origin &&
			event.source === frame?.contentWindow &&
			event.data?.type === 'wangh:dsh:model-preferences'
		) {
			showSettings.set({ tab: 'models' });
			return;
		}
		if (
			event.origin === window.origin &&
			event.source === frame?.contentWindow &&
			event.data?.type === 'wangh:dsh:preferences-request'
		) {
			publishPreferences($theme, $settings, backgroundImageUrl);
			return;
		}
		if (event.data?.type === DSH_CHAT_FORKED_MESSAGE) {
			const childId = dshChatForkedMessage(
				event,
				window.origin,
				frame?.contentWindow ?? null,
				frameSessionId
			);
			if (childId !== null) onChatForked(childId);
			return;
		}
		if (
			event.origin === window.origin &&
			event.source === frame?.contentWindow &&
			event.data?.sessionId === frameSessionId
		) {
			if (event.data.type === 'wangh:dsh:market-open') {
				showSkillMarket.set(true);
				return;
			}
			if (event.data.type === 'wangh:dsh:market-use-result') {
				window.dispatchEvent(
					new CustomEvent('wangh:skill-market-use-result', { detail: event.data })
				);
				return;
			}
		}
		if (event.data?.type === DSH_MODEL_SELECTED_MESSAGE) {
			if (navigationPending || (rebindTargetKey && rebindTargetKey !== chatId)) return;
			const selected = dshModelSelectedMessage(
				event,
				window.origin,
				frame?.contentWindow ?? null,
				rebindSessionId && rebindTargetKey ? rebindSessionId : frameSessionId
			);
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
				rebindTarget !== chatId ||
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
			if (frameFolderId !== folderId)
				onWorkspaceBound({
					sessionId: frameSessionId,
					workspaceRoot: frameWorkspaceRoot,
					folderId: frameFolderId
				});
			frameLocation = resolveDshSurfaceLocation(frameLocation, {
				apiBaseUrl: WEBUI_API_BASE_URL,
				chatId: boundChatId,
				modelId,
				projectId,
				folderId,
				locale
			});
			markReady();
			applyPendingWorkspaceBinding();
			return;
		}
		if (event.data?.type === DSH_WORKSPACE_BOUND_MESSAGE) {
			const binding = dshWorkspaceBindingMessage(
				event,
				window.origin,
				frame?.contentWindow ?? null
			);
			if (
				binding !== null &&
				phase === 'ready' &&
				boundChatId === chatId &&
				rebindTargetKey === ''
			) {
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
			if (
				event.data.sessionId !== frameSessionId ||
				rebindTargetKey !== '' ||
				boundChatId !== chatId
			)
				return;
			onPromptAccepted(typeof event.data.text === 'string' ? event.data.text : '');
			// The accepted prompt already promotes this resident native session.
			// OpenWebUI materializes the same draft id, so no transport rebind is needed.
			return;
		}
		const runtime = dshRuntimeStateMessage(event, window.origin, frame?.contentWindow ?? null);
		if (runtime !== null) {
			if (
				rebindTargetKey !== '' ||
				(frameSessionId !== null && runtime.sessionId !== frameSessionId)
			)
				return;
			frameRuntime = runtime;
			finishStartup();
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
		finishStartup();
	};

	const handleOnline = () => {
		if (phase === 'error' && errorAction === 'retry') retry();
	};
	const handleConnectionError = () => {
		void checkRuntime(generation);
	};
	const handleDefaultModeChanged = () => {
		frame?.contentWindow?.postMessage({ type: 'wangh:default-mode-changed' }, window.origin);
	};

	let shortcutDocument: Document | null = null;
	const forwardShortcut = (event: KeyboardEvent) => {
		if (!matchShortcut(event)) return;
		const forwarded = new KeyboardEvent('keydown', {
			key: event.key,
			code: event.code,
			ctrlKey: event.ctrlKey,
			metaKey: event.metaKey,
			shiftKey: event.shiftKey,
			altKey: event.altKey,
			cancelable: true
		});
		if (!document.dispatchEvent(forwarded)) event.preventDefault();
	};
	const forwardFramePointer = () => window.dispatchEvent(new Event('wangh:embedded-pointerdown'));
	const bindFrameShortcuts = () => {
		shortcutDocument?.removeEventListener('keydown', forwardShortcut);
		shortcutDocument?.removeEventListener('pointerdown', forwardFramePointer, true);
		shortcutDocument = frame?.contentDocument ?? null;
		shortcutDocument?.addEventListener('keydown', forwardShortcut);
		shortcutDocument?.addEventListener('pointerdown', forwardFramePointer, true);
	};

	onMount(() => {
		window.addEventListener('online', handleOnline);
		window.addEventListener('message', handleMessage);
		window.addEventListener('wangh:workspace-bound', handleHostWorkspaceBound);
		window.addEventListener('wangh:connection-error', handleConnectionError);
		window.addEventListener('wangh:default-mode-changed', handleDefaultModeChanged);
		void start();
	});

	onDestroy(() => {
		finishPermissionConfirmation(false);
		window.removeEventListener('wangh:connection-error', handleConnectionError);
		window.removeEventListener('wangh:default-mode-changed', handleDefaultModeChanged);
		shortcutDocument?.removeEventListener('keydown', forwardShortcut);
		shortcutDocument?.removeEventListener('pointerdown', forwardFramePointer, true);
		generation += 1;
		rebindController?.abort();
		rebindController = null;
		frameSessionId = null;
		frameWorkspaceRoot = null;
		frameFolderId = null;
		pendingWorkspaceBinding = null;
		activePreviewRequests.clear();
		docxPreviewCache.clear();
		pptxPreviewCache.clear();
		clearStartupTimers();
		window.removeEventListener('online', handleOnline);
		window.removeEventListener('message', handleMessage);
		window.removeEventListener('wangh:workspace-bound', handleHostWorkspaceBound);
	});
</script>

<FullAccessConfirmation
	bind:show={showPermissionConfirm}
	onConfirm={() => finishPermissionConfirmation(true)}
	on:cancel={() => finishPermissionConfirmation(false)}
/>

{#if ImagePreview && showImagePreview}
	<svelte:component
		this={ImagePreview}
		bind:show={showImagePreview}
		src={previewImageSource}
		alt={previewImageAlt}
	/>
{/if}

{#if FileItemModal && previewFileItem && showFilePreview}
	<svelte:component this={FileItemModal} bind:show={showFilePreview} item={previewFileItem} />
{/if}

<section
	class="dsh-surface"
	aria-label={surfaceLabel}
	aria-busy={transitioning}
	data-dsh-surface="conversation"
>
	<div class="dsh-frame-seat">
		{#if frameSource}
			<iframe
				use:freezeDuringSidebarResize
				src={frameSource}
				title={surfaceLabel}
				data-dsh-conversation
				class:invisible={transitioning}
				inert={transitioning}
				bind:this={frame}
				allow="clipboard-read; clipboard-write"
				referrerpolicy="same-origin"
				on:error={handleFrameError}
				on:load={bindFrameShortcuts}
			></iframe>
		{/if}

		{#if transitioning}
			<div class="surface-state surface-progress" role="status">
				<Spinner className="size-5" />
				<span>{$i18n.t('Loading conversation')}</span>
			</div>
		{:else if phase === 'error'}
			<div class="surface-state surface-error" role="alert">
				<p>{error}</p>
				<button type="button" on:click={retry}
					>{$i18n.t(
						errorAction === 'refresh' ? 'Refresh' : errorAction === 'signin' ? 'Sign in' : 'Retry'
					)}</button
				>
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
