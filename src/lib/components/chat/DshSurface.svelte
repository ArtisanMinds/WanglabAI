<script lang="ts">
	import { createDshOfficePreviewBridge } from '$lib/utils/dshOfficePreviewBridge';
	import { getContext, onDestroy, onMount } from 'svelte';
	import { v4 as uuidv4 } from 'uuid';
	import { matchShortcut } from '$lib/shortcuts';
	import type { i18n as I18n } from 'i18next';
	import type { Writable } from 'svelte/store';

	import {
		WEBUI_API_BASE_URL,
		WEBUI_BASE_URL,
		WEBUI_BUILD_HASH
	} from '$lib/constants';
	import { settings, theme, showSkillMarket, showSettings, folders, user } from '$lib/stores';
	import { wanghProjectIdFromFolder } from '$lib/utils/wangh';
	import { folderTree } from '$lib/utils/folderTree';
	import { toast } from 'svelte-sonner';
	import Spinner from '$lib/components/common/Spinner.svelte';
	import FullAccessConfirmation from './FullAccessConfirmation.svelte';
	import { skillMarketSelection } from '$lib/stores';
	import type { SkillDraftRequest } from '$lib/utils/skill-market';
	import type { LibraryPassage } from '$lib/utils/libraryConversation';
	import { saveUISettings } from '$lib/utils/uiSettings';
	import { dshUserStoragePrefix } from '$lib/utils/dshStorage';
	import { freezeDuringSidebarResize } from '$lib/utils/iframeResize';
	import { resolveDshFileAttachment } from '$lib/apis/files';
	import { reserveDshHostControls } from '$lib/utils/iframeHostControls';
	import {
		DSH_CHAT_REBIND_MESSAGE,
		DSH_WIRE_VERSION,
		DSH_CHAT_REBOUND_MESSAGE,
		DSH_CHAT_TITLE_MESSAGE,
		DSH_CHAT_FORKED_MESSAGE,
		DSH_CREATE_FOLDER_MESSAGE,
		DSH_DOCX_PREVIEW_REQUEST_MESSAGE,
		DSH_MODEL_SELECTED_MESSAGE,
		DSH_OPEN_PANEL_MESSAGE,
		DSH_PROMPT_ACCEPTED_MESSAGE,
		DSH_PPTX_PREVIEW_REQUEST_MESSAGE,
		DSH_WORKSPACE_BOUND_MESSAGE,
		createDshPreferencesMessage,
		dshChatForkedMessage,
		dshContextPreferencesMessage,
		dshCompletionNotification,
		dshModelSelectedMessage,
		dshWorkspaceBindingMessage,
		dshRuntimeStateMessage,
		isDshFrameMessage,
		isDshCreateFolderMessage,
		isDshReadyMessage,
		dshSurfaceView,
		resolveDshSurfaceLocation,
		parseDshWorkspaceBinding,
		type DshChatRebindRequest,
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
	export let onOpenFile: ((path: string, line?: number, workspaceRoot?: string) => void | Promise<void>) | undefined = undefined;
	export let onChatForked: (chatId: string) => void = () => {};
	export let onWorkspaceBound: (binding: {
		sessionId: string;
		workspaceRoot: string;
		folderId?: string | null;
	}) => void = () => {};

	type Phase = 'starting' | 'loading' | 'ready' | 'error';

	const i18n: Writable<I18n> = getContext('i18n');
	const reportChatEvent =
		getContext<((event: NonNullable<ReturnType<typeof dshCompletionNotification>>) => Promise<void>) | undefined>('chatEventHandler');
	let frameSource = '';
	let frameDocumentId = 0;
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
	let recoveryAttempted = false;
	// A conversation that was ready once retries transient failures by itself.
	let readyOnce = false;
	let recoveryTimer: ReturnType<typeof setTimeout> | null = null;
	let recoveryAttempt = 0;
	const RECOVERY_DELAYS_MS = [1_000, 2_000, 4_000, 8_000, 15_000];
	// A first start that fails transiently (busy server, workspace still starting) retries
	// quietly a few times before the error is shown; a successful start resets the budget.
	const STARTUP_RETRY_DELAYS_MS = [1_000, 2_500, 5_000];
	let startupRetry = 0;
	let startupRetryTarget = '';
	let startupRetrying = false;
	let initialRecoveryTarget = '';
	let residentDraft = false;
	let boundChatId = '';
	let boundTargetKey = '';
	let frameStartModelId = '';
	let rebindTarget = '';
	let rebindTargetKey = '';
	let rebindRequestId = '';
	let rebindSessionId = '';
	let rebindWorkspaceRoot = '';
	let rebindFolderId: string | null = null;
	let workspaceRebinding = false;
	let pendingWorkspaceBinding: (DshWorkspaceBinding & { replacesSessionId?: string }) | null = null;
	let rebindController: AbortController | null = null;
	let frameStartTargetKey = '';
	let pendingPanel: DshPanel | null = null;
	let pendingSkillUse: (SkillDraftRequest & { chatId: string }) | null = null;
	const officePreview = createDshOfficePreviewBridge();
	let ImagePreview: typeof import('$lib/components/common/ImagePreview.svelte').default;
	let previewImageSource = '';
	let previewImageAlt = '';
	let showImagePreview = false;
	let FileItemModal: typeof import('$lib/components/common/FileItemModal.svelte').default;
	let previewFileItem: { id: string; type: string; name: string; url?: string; meta?: { content_type: string }; size?: number } | null = null;
	let localPreviewUrl: string | null = null;
	$: if (!showFilePreview && localPreviewUrl) {
		URL.revokeObjectURL(localPreviewUrl);
		localPreviewUrl = null;
	}
	let showFilePreview = false;
	let previewOwner = '';
	const clearPreviews = () => {
		officePreview.clear();
		showFilePreview = false;
		previewFileItem = null;
		showImagePreview = false;
		if (localPreviewUrl) URL.revokeObjectURL(localPreviewUrl);
		localPreviewUrl = null;
	};
	$: if (previewOwner !== JSON.stringify([$user?.id, chatId])) {
		previewOwner = JSON.stringify([$user?.id, chatId]);
		clearPreviews();
	}
	$: officePreviewScope = [previewOwner, frameSessionId ?? '', frameWorkspaceRoot ?? '', previewFileItem?.name ?? ''];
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
		const owner = previewOwner;
		const request = generation;
		const previewSession = frameSessionId;
		try {
			FileItemModal ??= (await import('$lib/components/common/FileItemModal.svelte')).default;
			if (request !== generation || owner !== previewOwner || previewSession !== frameSessionId || transitioning) return;
			previewFileItem = { id, type: 'file', name: $i18n.t('File') };
			showFilePreview = true;
		} catch {
			if (request === generation && owner === previewOwner && previewSession === frameSessionId && !transitioning)
				toast.error($i18n.t('Failed to load file'));
		}
	};

	const previewImage = async (src: string, alt: string) => {
		const owner = previewOwner;
		const request = generation;
		const previewSession = frameSessionId;
		previewImageSource = src;
		previewImageAlt = alt;
		ImagePreview ??= (await import('$lib/components/common/ImagePreview.svelte')).default;
		if (request !== generation || owner !== previewOwner || previewSession !== frameSessionId || transitioning) return;
		showImagePreview = true;
	};

	let normalizedLocale: 'zh' | 'en';
	$: surfaceLabel = $i18n.t('Conversation');
	$: normalizedLocale = locale.toLowerCase().startsWith('zh') ? 'zh' : 'en';
	$: targetKey = chatId;
	$: if (
		frameSource &&
		targetKey !== (rebindTargetKey || boundTargetKey || frameStartTargetKey)
	) {
		if (frameSessionId !== null) void rebind();
		else if (errorAction === 'retry') start(true);
	}
	$: if (
		frameSource && frameSessionId === null &&
		(phase === 'loading' || phase === 'error') && errorAction === 'retry' &&
		frameStartTargetKey === targetKey && frameStartModelId && modelId && modelId !== frameStartModelId
	) {
		// A frame started without a model lets the server use the chat's own;
		// only a stale explicit initial model needs this repair.
		// Repair a stale initial model without replacing an initialized editor.
		start(true);
	}
	// Rebinds can change phase inside the preceding reactive statements.
	$: view = dshSurfaceView({
		navigationPending, phase, errorAction, workspaceRebinding, chatId, boundChatId, frameSessionId, rebindSessionId
	});
	$: transitioning = view.hidden;

	const clearStartupTimers = () => {
		if (startupTimer !== null) clearTimeout(startupTimer);
		if (startupHintTimer !== null) clearTimeout(startupHintTimer);
		startupTimer = null;
		startupHintTimer = null;
	};
	const hasFatalError = () => phase === 'error' && errorAction !== 'retry';
	const failSurface = (message: string, action: typeof errorAction = 'retry') => {
		if (action === 'retry' && hasFatalError()) return;
		workspaceRebinding = false;
		// A resident runtime can recover the active request without a new host navigation.
		if (action !== 'retry' || rebindRequestId === '') {
			if (boundChatId === chatId) rebindTargetKey = '';
			rebindTarget = '';
		}
		error = message;
		errorAction = action;
		phase = 'error';
		clearStartupTimers();
		scheduleRecovery();
	};

	const clearRecovery = () => {
		if (recoveryTimer !== null) clearTimeout(recoveryTimer);
		recoveryTimer = null;
		startupRetrying = false;
	};
	const scheduleRecovery = () => {
		clearRecovery();
		if (!readyOnce && phase === 'error' && errorAction === 'retry' && !navigationPending) {
			if (startupRetryTarget !== chatId) {
				startupRetryTarget = chatId;
				startupRetry = 0;
			}
			if (startupRetry >= STARTUP_RETRY_DELAYS_MS.length) return;
			const delay = STARTUP_RETRY_DELAYS_MS[startupRetry];
			startupRetry += 1;
			startupRetrying = true;
			recoveryTimer = setTimeout(() => {
				recoveryTimer = null;
				startupRetrying = false;
				if (!readyOnce && phase === 'error' && errorAction === 'retry' && startupRetryTarget === chatId) retry();
			}, delay);
			return;
		}
		if (!readyOnce || phase !== 'error' || errorAction !== 'retry') return;
		const delay = RECOVERY_DELAYS_MS[Math.min(recoveryAttempt, RECOVERY_DELAYS_MS.length - 1)];
		recoveryAttempt += 1;
		recoveryTimer = setTimeout(() => {
			recoveryTimer = null;
			recoverNow();
		}, delay);
	};
	// Connectivity signals retry at once; the unsent composer stays in the resident frame.
	const recoverNow = () => {
		if (!readyOnce || phase !== 'error' || errorAction !== 'retry' || navigationPending) return;
		clearRecovery();
		retry();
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
					headers: { 'X-Wanglab-Client-Build': WEBUI_BUILD_HASH },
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
			// A slow or interrupted probe says nothing about the frame still loading;
			// the startup timeout remains the bound for a runtime that never answers.
			if (auth === null || version === null) return;
			if (!auth.ok || !version.ok) {
				if (phase !== 'ready') failSurface($i18n.t('Conversation runtime is unavailable'));
				return;
			}
			const release = await version.json();
			if (request === generation) applyRuntimeVersion(release);
		} catch {
			// An unreadable version body is as inconclusive as a timeout.
		} finally {
			if (runtimeCheckGeneration === request) runtimeCheckGeneration = null;
		}
	};
	const applyRuntimeVersion = (release: { dsh_wire_version?: unknown; build_hash?: unknown }) => {
		if (typeof release.dsh_wire_version === 'string' && release.dsh_wire_version !== DSH_WIRE_VERSION) {
			failSurface($i18n.t('The service has been updated. Refresh this page.'), 'refresh');
			return;
		}
	};
	const handleRuntimeVersion = (event: Event) => {
		const release = (event as CustomEvent<unknown>).detail;
		if (typeof release === 'object' && release !== null) applyRuntimeVersion(release);
	};

	const armStartupTimers = (request: number) => {
		clearStartupTimers();
		startupHintTimer = setTimeout(() => {
			if (request === generation && phase === 'loading') {
				void checkRuntime(request);
			}
		}, 700);
		startupTimer = setTimeout(() => {
			if (request !== generation || (phase !== 'loading' && !workspaceRebinding)) return;
			if (recoverInitialDraft()) return;
			failSurface($i18n.t('Conversation runtime is unavailable'));
		}, 30_000);
	};

	const markReady = () => {
		if (hasFatalError()) return;
		recoveryAttempted = false;
		workspaceRebinding = false;
		phase = 'ready';
		readyOnce = true;
		recoveryAttempt = 0;
		startupRetry = 0;
		clearRecovery();
		clearStartupTimers();
		flushSkillUse();
		flushDraftInsertion();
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
			if (recoverInitialDraft(frameRuntime)) return;
			failSurface($i18n.t('Conversation runtime is unavailable'));
			return;
		}
		markReady();
		applyPendingWorkspaceBinding();
		if (boundTargetKey !== targetKey) void rebind();
	};

	export const hasError = () => phase === 'error';
	/** Reload the frame after the host changed what the server will serve for it. */
	export const restart = () => start(true);

	const flushSkillUse = () => {
		if (
			!pendingSkillUse ||
			phase !== 'ready' ||
			workspaceRebinding ||
			!frame?.contentWindow ||
			boundChatId !== pendingSkillUse.chatId ||
			chatId !== pendingSkillUse.chatId
		)
			return;
		const { skillId, prompt, requestId, enableSubagents } = pendingSkillUse;
		pendingSkillUse = null;
		frame.contentWindow.postMessage(
			{
				type: 'wangh:dsh:market-use',
				sessionId: frameSessionId,
				skillId,
				prompt,
				enableSubagents,
				requestId
			},
			window.origin
		);
	};

	type DraftImage = { name: string; dataUrl: string };
	let pendingDraftInsertion: { chatId: string; requestId: string; text: string; image?: DraftImage; passage?: LibraryPassage; file?: File;
		sent: boolean; attempts: number; resolve: (ok: boolean) => void; timer: ReturnType<typeof setTimeout>;
		resend: ReturnType<typeof setTimeout> | null } | null = null;
	// The frame answers at once; an unanswered or refused insertion (editor still mounting,
	// a send in flight) is sent again under the same request id, which the frame applies once.
	const DRAFT_RESEND_MS = 1_500;
	const DRAFT_REFUSED_RETRY_MS = 600;
	const DRAFT_ATTEMPTS = 10;
	const finishDraftInsertion = (ok: boolean) => {
		if (!pendingDraftInsertion) return;
		clearTimeout(pendingDraftInsertion.timer);
		if (pendingDraftInsertion.resend !== null) clearTimeout(pendingDraftInsertion.resend);
		pendingDraftInsertion.resolve(ok);
		pendingDraftInsertion = null;
	};
	const resendDraftInsertion = (delay: number) => {
		const pending = pendingDraftInsertion;
		if (!pending) return;
		if (pending.resend !== null) clearTimeout(pending.resend);
		pending.resend = setTimeout(() => {
			if (pendingDraftInsertion !== pending) return;
			pending.resend = null;
			if (pending.attempts >= DRAFT_ATTEMPTS) {
				finishDraftInsertion(false);
				return;
			}
			pending.sent = false;
			flushDraftInsertion();
		}, delay);
	};
	const flushDraftInsertion = () => {
		const pending = pendingDraftInsertion;
		if (!pending || pending.sent || phase !== 'ready' || workspaceRebinding || !frame?.contentWindow ||
			boundChatId !== pending.chatId || chatId !== pending.chatId) return;
		pending.sent = true;
		pending.attempts += 1;
		frame.contentWindow.postMessage({ type: 'wangh:dsh:insert-draft', sessionId: frameSessionId,
			requestId: pending.requestId, text: pending.text, ...(pending.image ? { image: pending.image } : {}),
			...(pending.passage ? { passage: pending.passage } : {}), ...(pending.file ? { file: pending.file } : {}) },
			window.origin);
		resendDraftInsertion(DRAFT_RESEND_MS);
	};
	const receiveDraftInsertionResult = (ok: boolean) => {
		if (ok || (pendingDraftInsertion?.attempts ?? DRAFT_ATTEMPTS) >= DRAFT_ATTEMPTS) finishDraftInsertion(ok);
		else resendDraftInsertion(DRAFT_REFUSED_RETRY_MS);
	};
	/**
	 * Append Library or other host context to the existing composer; never sends it.
	 * Waits through the conversation's startup, including its quiet retries.
	 * @param text - draft context; may be empty when an image is attached.
	 * @param image - optional PNG or JPEG data URL attached like a pasted image.
	 * @returns whether the composer accepted the text and image.
	 */
	const insertInDraft = (text: string, image?: DraftImage, passage?: LibraryPassage, file?: File): Promise<boolean> => {
		finishDraftInsertion(false);
		return new Promise((resolve) => {
			pendingDraftInsertion = { chatId, text, image, passage, file, requestId: uuidv4(), sent: false, attempts: 0, resolve,
				timer: setTimeout(() => finishDraftInsertion(false), 60_000), resend: null };
			flushDraftInsertion();
		});
	};
	export const insertPromptInDraft = (text: string, image?: DraftImage): Promise<boolean> =>
		((!text.trim() && !image) || text.length > 32_000) ? Promise.resolve(false) : insertInDraft(text, image);
	export const insertPassageInDraft = (passage: LibraryPassage, image?: DraftImage): Promise<boolean> =>
		passage.text.trim() || image ? insertInDraft('', image, passage) : Promise.resolve(false);
	// Opening the market reads the Session's skill catalog in the background, so
	// a skill chosen after a long idle does not wait for a cold catalog.
	let marketWarmed = false;
	$: if (!$showSkillMarket) marketWarmed = false;
	$: if ($showSkillMarket && !marketWarmed && phase === 'ready' && !workspaceRebinding &&
		frameSessionId !== null && boundChatId === chatId && frame?.contentWindow) {
		marketWarmed = true;
		frame.contentWindow.postMessage({ type: 'wangh:dsh:market-prewarm', sessionId: frameSessionId }, window.origin);
	}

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
		if (phase !== 'ready' || workspaceRebinding || target === null || target === undefined) {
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
		background: string,
		selectedLocale: 'en' | 'zh'
	) => {
		frame?.contentWindow?.postMessage(
			{ ...createDshPreferencesMessage(selectedTheme, preferences, background, selectedLocale),
				openFilesInHost: onOpenFile !== undefined },
			window.origin
		);
	};

	$: if (phase === 'ready' && frameSessionId !== null) publishChatTitle(chatTitle);
	// Language changes update the resident runtime's preferences so unsent
	// composer content and attachments keep their current owners.
	$: if (phase === 'ready') publishPreferences($theme, $settings, backgroundImageUrl, normalizedLocale);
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
		const surfaceUrl = `${location.url}&${new URLSearchParams({ v: WEBUI_BUILD_HASH })}`;
		if (!force && frameSource === surfaceUrl) {
			frameLocation = location;
			return;
		}

		const request = ++generation;
		rebindController?.abort();
		rebindController = null;
		recoveryAttempted = false;
		readyOnce = false;
		recoveryAttempt = 0;
		clearRecovery();
		residentDraft = false;
		clearPreviews();
		boundChatId = '';
		boundTargetKey = '';
		rebindTarget = '';
		rebindTargetKey = '';
		rebindRequestId = '';
		rebindSessionId = '';
		rebindWorkspaceRoot = '';
		rebindFolderId = null;
		workspaceRebinding = false;
		pendingWorkspaceBinding = null;
		pendingPanel = null;
		frameStartTargetKey = targetKey;
		frameStartModelId = modelId;
		frameLocation = location;
		phase = 'starting';
		errorAction = 'retry';
		frameSessionId = null;
		frameRuntime = null;
		frameWorkspaceRoot = null;
		frameFolderId = null;
		error = '';
		// A new document gets a new WindowProxy, so queued messages from an
		// abandoned startup cannot mark its replacement ready. Rebinds keep it.
		frameDocumentId += 1;
		frameSource = surfaceUrl;
		phase = 'loading';
		armStartupTimers(request);
	};

	const rebind = async (
		providedWorkspace?: DshWorkspaceBinding,
		recovery?: { sessionId: string; root: string; agentPreset?: string;
			imageGeneration?: { resolution: '1K' | '2K' | '4K'; aspectRatio: string } },
		replacesSessionId?: string
	) => {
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
		const metadataOnly = phase === 'ready' && boundChatId === targetChatId &&
			providedWorkspace?.sessionId === frameSessionId &&
			providedWorkspace?.root === frameWorkspaceRoot;
		// History replacement clears the native main view until its new follow is ready.
		// An edited turn instead keeps the current view on screen until the replacement renders.
		workspaceRebinding = providedWorkspace !== undefined && boundChatId === targetChatId && frameSessionId !== null &&
			(providedWorkspace.sessionId === frameSessionId || providedWorkspace.chatPath === '/' ||
				replacesSessionId === frameSessionId);
		rebindTarget = targetChatId;
		rebindTargetKey = targetKey;
		rebindRequestId = '';
		rebindSessionId = '';
		rebindWorkspaceRoot = '';
		rebindFolderId = null;
		clearPreviews();
		if (!metadataOnly) phase = 'loading';
		error = '';
		errorAction = 'retry';
		armStartupTimers(request);
		const basePath = `${WEBUI_API_BASE_URL}/wanglab/dsh/chats/${encodeURIComponent(targetChatId)}`;
		const query = new URLSearchParams();
		if (targetModelId) query.set('model', targetModelId);
		if (targetProjectId !== null) query.set('projectId', String(targetProjectId));
		if (targetFolderId) query.set('folderId', targetFolderId);
		if (recovery !== undefined) {
			query.set('recoverSessionId', recovery.sessionId);
			query.set('recoverWorkspaceRoot', recovery.root);
			if (recovery.agentPreset) query.set('recoverAgentPreset', recovery.agentPreset);
			if (recovery.imageGeneration) query.set('recoverImageGeneration', JSON.stringify(recovery.imageGeneration));
		}
		const workspaceUrl = `${basePath}/_wangh/workspace${query.size > 0 ? `?${query}` : ''}`;
		try {
			let workspace = recovery === undefined
				? providedWorkspace ?? (workspaceBinding?.chatId === targetChatId ? workspaceBinding : undefined)
				: undefined;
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
			if (recovery !== undefined &&
				(workspace.sessionId !== recovery.sessionId || workspace.root !== recovery.root)) {
				throw new Error('Conversation binding changed during recovery');
			}
			if (request !== generation || frame?.contentWindow !== target || hasFatalError()) return;
			const requestId = uuidv4();
			rebindRequestId = requestId;
			rebindSessionId = workspace.sessionId;
			rebindWorkspaceRoot = workspace.root;
			rebindFolderId = workspace.folderId ?? null;
			residentDraft = workspace.chatPath === '/';
			const message: DshChatRebindRequest = {
				type: DSH_CHAT_REBIND_MESSAGE,
				requestId,
				basePath,
				sessionId: workspace.sessionId,
				workspaceRoot: workspace.root,
				modelId: targetModelId,
				isImageModel,
				chatTitle: chatTitle.trim() || null,
				...(replacesSessionId === undefined ? {} : { replacesSessionId }),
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
		// Boot can fail before its first ready message. Recover the identity
		// already injected into this document so retry retains its service tree.
		if (frameSessionId === null) {
			const binding = residentWorkspaceBinding();
			if (binding !== null) {
				frameSessionId = binding.sessionId;
				frameWorkspaceRoot = binding.root;
				frameFolderId = binding.folderId ?? null;
				residentDraft = binding.chatPath === '/';
			}
		}
		if (frameSource && frameSessionId !== null) {
			void rebind(undefined, residentDraft && frameWorkspaceRoot !== null
				? { sessionId: frameSessionId, root: frameWorkspaceRoot, agentPreset: frameRuntime?.agentPreset,
					imageGeneration: frameRuntime?.imageGeneration }
				: undefined);
		} else if (!recoverInitialDraft()) start(true);
	};

	const residentWorkspaceBinding = (): DshWorkspaceBinding | null => {
		try {
			const residentWindow = frame?.contentWindow as (Window & { __WANGH_WORKSPACE__?: unknown }) | null;
			const binding = parseDshWorkspaceBinding(residentWindow?.__WANGH_WORKSPACE__);
			return binding?.chatId === chatId ? binding : null;
		} catch {
			return null;
		}
	};

	const recoverInitialDraft = (runtime?: NonNullable<typeof frameRuntime>): boolean => {
		if (
			navigationPending || hasFatalError() || boundChatId !== '' || rebindTargetKey !== '' ||
			frameStartTargetKey !== chatId || initialRecoveryTarget === chatId
		) return false;
		const binding = residentWorkspaceBinding();
		if (
			binding === null || binding.chatPath !== '/' || binding.chatId !== chatId ||
			(runtime !== undefined && runtime.sessionId !== binding.sessionId)
		) return false;
		initialRecoveryTarget = chatId;
		frameSessionId = binding.sessionId;
		frameWorkspaceRoot = binding.root;
		frameFolderId = binding.folderId ?? null;
		residentDraft = true;
		// Reinitialize the original binding before retrying it in the resident editor.
		void rebind(undefined, { sessionId: binding.sessionId, root: binding.root,
			agentPreset: runtime?.agentPreset, imageGeneration: runtime?.imageGeneration });
		return true;
	};

	const handleFrameError = () => {
		if (phase !== 'loading' && phase !== 'starting') return;
		failSurface($i18n.t('Conversation runtime is unavailable'));
	};

	const handleHostWorkspaceBound = (event: Event) => {
		const binding = parseDshWorkspaceBinding((event as CustomEvent<unknown>).detail);
		if (binding === null || binding.chatId !== chatId) return;
		const replaces = (event as CustomEvent<{ replacesSessionId?: unknown }>).detail?.replacesSessionId;
		const sameFrameBinding =
			binding.sessionId === frameSessionId &&
			binding.root === frameWorkspaceRoot &&
			(binding.folderId ?? null) === frameFolderId;
		if (sameFrameBinding && rebindTargetKey === '') return;
		if (rebindTarget === binding.chatId && rebindSessionId === binding.sessionId &&
			rebindWorkspaceRoot === binding.root && rebindFolderId === (binding.folderId ?? null)) return;
		// A host binding can arrive while the resident document is still loading
		// or while an older rebind is waiting for its ACK. Keep the newest binding
		// and apply it after the current lifecycle point instead of losing it.
		if ((phase !== 'ready' && phase !== 'error') || rebindTargetKey !== '') {
			pendingWorkspaceBinding = { ...binding, ...(typeof replaces === 'string' ? { replacesSessionId: replaces } : {}) };
			return;
		}
		// The resident editor names the Session it replaces when it can keep that view on screen.
		void rebind(binding, undefined, phase === 'ready' && typeof replaces === 'string' ? replaces : undefined);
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
		void rebind(pending, undefined, pending.replacesSessionId);
	};

	$: if (boundChatId && frame?.contentWindow && phase === 'ready' && $user?.id) {
		const prefix = dshUserStoragePrefix($user.id);
		const key = prefix + boundChatId + '.dsh-notification.v4';
		const owner = frame.contentWindow as Window & { __DSH_STORAGE_NAMESPACE__?: string };
		try {
			const source = 'dsh.' + owner.__DSH_STORAGE_NAMESPACE__;
			if (source === prefix + boundChatId) sessionStorage.removeItem(key);
			else if (source.startsWith(prefix)) sessionStorage.setItem(key, source + '.dsh-notification.v4');
		} catch { /* Storage may be disabled. */ }
	}

	const handleMessage = async (event: MessageEvent) => {
		if ($user?.id && !transitioning && phase === 'ready' && boundChatId === chatId) {
			const completion = dshCompletionNotification(event, window.origin, frame?.contentWindow ?? null, boundChatId, frameSessionId);
			if (completion !== null) {
				await reportChatEvent?.(completion);
				return;
			}
		}
		if (event.origin === window.origin && event.source === frame?.contentWindow &&
			event.data?.type === 'wangh:dsh:insert-draft-result' &&
			event.data.sessionId === frameSessionId && event.data.requestId === pendingDraftInsertion?.requestId) {
			receiveDraftInsertionResult(event.data.ok === true);
			return;
		}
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
				publishPreferences($theme, $settings, backgroundImageUrl, normalizedLocale);
			});
			return;
		}
		if (
			event.origin === window.origin && event.source === frame?.contentWindow &&
			event.data?.type === 'wangh:dsh:code-render' && typeof event.data.renderCodeBlocks === 'boolean'
		) {
			void saveUISettings({ renderCodeBlocks: event.data.renderCodeBlocks }).then((ok) => {
				if (!ok) toast.error($i18n.t('Failed to update settings'));
				publishPreferences($theme, $settings, backgroundImageUrl, normalizedLocale);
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
			if (typeof event.data.path === 'string' && onOpenFile) {
				if (transitioning || phase !== 'ready' || event.data.sessionId !== frameSessionId) return;
				const { path, line } = event.data;
				if (line !== undefined && (!Number.isSafeInteger(line) || line < 1)) return;
				try { await onOpenFile(path, line, frameWorkspaceRoot ?? undefined); }
				catch { toast.error($i18n.t('Failed to load file')); }
				return;
			}
			if (event.data.attachment) {
				const owner = previewOwner;
				const previewSession = frameSessionId;
				try {
					const id = await resolveDshFileAttachment(localStorage.token, event.data.attachment);
					if (owner !== previewOwner || event.source !== frame?.contentWindow || previewSession !== frameSessionId || transitioning) return;
					await previewFile(id);
				} catch {
					if (owner === previewOwner && previewSession === frameSessionId && !transitioning) toast.error($i18n.t('Failed to load file'));
				}
				return;
			}
			if (event.data.file instanceof File) {
				const file = event.data.file;
				const owner = previewOwner;
				const previewSession = frameSessionId;
				FileItemModal ??= (await import('$lib/components/common/FileItemModal.svelte')).default;
				if (owner !== previewOwner || event.source !== frame?.contentWindow || previewSession !== frameSessionId || transitioning) return;
				if (localPreviewUrl) URL.revokeObjectURL(localPreviewUrl);
				localPreviewUrl = URL.createObjectURL(file);
				previewFileItem = { id: localPreviewUrl, type: 'workspace_file', name: file.name, url: localPreviewUrl, meta: { content_type: file.type }, size: file.size };
				showFilePreview = true;
				return;
			}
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
		const contextPreferences = dshContextPreferencesMessage(event, window.origin, frame?.contentWindow ?? null);
		if (contextPreferences !== null) {
			void saveUISettings({ 'dsh-context': { ...$settings['dsh-context'], ...contextPreferences } }).then((ok) => {
				if (!ok) toast.error($i18n.t('Failed to update settings'));
				publishPreferences($theme, $settings, backgroundImageUrl, normalizedLocale);
			});
			return;
		}
		if (
			event.origin === window.origin &&
			event.source === frame?.contentWindow &&
			event.data?.type === 'wangh:dsh:preferences-request'
		) {
			publishPreferences($theme, $settings, backgroundImageUrl, normalizedLocale);
			return;
		}
		if (event.data?.type === DSH_CHAT_FORKED_MESSAGE) {
			if (navigationPending || rebindTargetKey !== '' || phase !== 'ready' || boundChatId !== chatId) return;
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
				if (event.data.skillId === 'professional-search') skillMarketSelection.set('professional-search');
				showSkillMarket.set(true);
				return;
			}
			if (event.data.type === 'wangh:dsh:market-use-result') {
				window.dispatchEvent(
					new CustomEvent('wangh:skill-market-use-result', { detail: event.data })
				);
				if (event.data.ok === true && event.data.openExtensions === true) {
					frame?.contentWindow?.postMessage(
						{ type: 'wangh:dsh:open-extensions', sessionId: frameSessionId },
						window.origin
					);
				}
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
				failSurface($i18n.t('Conversation runtime is unavailable'));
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
			if (frameFolderId !== folderId && pendingWorkspaceBinding === null)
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
				if (frameSessionId !== binding.sessionId || frameWorkspaceRoot !== binding.workspaceRoot) {
					clearPreviews();
				}
				frameSessionId = binding.sessionId;
				frameWorkspaceRoot = binding.workspaceRoot;
				frameFolderId = binding.folderId ?? null;
				onWorkspaceBound(binding);
			}
			return;
		}
		if (
			(event.data?.type === DSH_PPTX_PREVIEW_REQUEST_MESSAGE ||
				event.data?.type === DSH_DOCX_PREVIEW_REQUEST_MESSAGE) &&
			event.origin === window.origin &&
			event.source === (frame?.contentWindow ?? null)
		) {
			void officePreview.handle(event, window.origin, frame?.contentWindow ?? null, {
				sessionId: frameSessionId, workspaceRoot: frameWorkspaceRoot
			});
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
			// A same-chat reconnect keeps the bound chat; only a pending retarget drops the event.
			if (
				event.data.sessionId !== frameSessionId ||
				(rebindTargetKey !== '' && rebindTargetKey !== boundTargetKey) ||
				boundChatId !== chatId
			)
				return;
			onPromptAccepted(typeof event.data.text === 'string' ? event.data.text : '');
			residentDraft = false;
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
			if (runtime.recoverable) {
				if (navigationPending || boundChatId !== chatId || runtime.chatId !== chatId ||
					frameSessionId === null || frameWorkspaceRoot === null ||
					runtime.workspaceRoot !== frameWorkspaceRoot || hasFatalError()) return;
				frameRuntime = runtime;
				if (recoveryAttempted) return;
				recoveryAttempted = true;
				void rebind(undefined, { sessionId: frameSessionId, root: frameWorkspaceRoot,
					agentPreset: runtime.agentPreset, imageGeneration: runtime.imageGeneration });
				return;
			}
			frameRuntime = runtime;
			if (!runtime.ready) {
				console.error('DSH conversation initialization failed:', runtime.error);
				if (recoverInitialDraft(runtime)) return;
				failSurface($i18n.t('Conversation runtime is unavailable'));
				return;
			}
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
		const bootWorkspace = residentWorkspaceBinding();
		frameFolderId = bootWorkspace?.sessionId === frameSessionId && bootWorkspace.root === frameWorkspaceRoot
			? bootWorkspace.folderId ?? null
			: new URL(frameSource, window.origin).searchParams.get('folderId');
		boundChatId = frameLocation?.chatId ?? chatId;
		boundTargetKey = frameStartTargetKey || targetKey;
		finishStartup();
	};

	const handleOnline = () => {
		if (readyOnce) recoverNow();
		else if (phase === 'error' && errorAction === 'retry') retry();
	};
	const handleVisibility = () => {
		if (document.visibilityState === 'visible') recoverNow();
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
		const residentWindow = (frame?.contentWindow ?? null) as (Window & { __WANGH_WORKSPACE__?: unknown }) | null;
		residentDraft = parseDshWorkspaceBinding(residentWindow?.__WANGH_WORKSPACE__)?.chatPath === '/';
		shortcutDocument?.removeEventListener('keydown', forwardShortcut);
		shortcutDocument?.removeEventListener('pointerdown', forwardFramePointer, true);
		shortcutDocument = frame?.contentDocument ?? null;
		shortcutDocument?.addEventListener('keydown', forwardShortcut);
		shortcutDocument?.addEventListener('pointerdown', forwardFramePointer, true);
	};

	onMount(() => {
		window.addEventListener('online', handleOnline);
		window.addEventListener('wangh:connection-restored', recoverNow);
		document.addEventListener('visibilitychange', handleVisibility);
		window.addEventListener('message', handleMessage);
		window.addEventListener('wangh:workspace-bound', handleHostWorkspaceBound);
		window.addEventListener('wangh:connection-error', handleConnectionError);
		window.addEventListener('wangh:runtime-version', handleRuntimeVersion);
		window.addEventListener('wangh:default-mode-changed', handleDefaultModeChanged);
		void start();
	});

	onDestroy(() => {
		finishDraftInsertion(false);
		recoveryAttempted = false;
		clearPreviews();
		finishPermissionConfirmation(false);
		window.removeEventListener('wangh:connection-error', handleConnectionError);
		window.removeEventListener('wangh:runtime-version', handleRuntimeVersion);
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
		clearStartupTimers();
		clearRecovery();
		window.removeEventListener('online', handleOnline);
		window.removeEventListener('wangh:connection-restored', recoverNow);
		document.removeEventListener('visibilitychange', handleVisibility);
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
	<svelte:component
		this={FileItemModal}
		bind:show={showFilePreview}
		item={previewFileItem}
		renderDocx={(buffer) => officePreview.readDocx(officePreviewScope, buffer)}
		renderPptx={(buffer) => officePreview.readPptx(officePreviewScope, buffer)}
	/>
{/if}

<section
	class="dsh-surface"
	aria-label={surfaceLabel}
	aria-busy={view.inert}
	data-dsh-surface="conversation"
>
	<div class="dsh-frame-seat">
		{#if frameSource}
			{#key frameDocumentId}
				<iframe
					use:freezeDuringSidebarResize
					use:reserveDshHostControls={$theme}
					src={frameSource}
					title={surfaceLabel}
					data-dsh-conversation={chatId}
					class:invisible={view.hidden || startupRetrying}
					inert={view.inert}
					bind:this={frame}
					allow="clipboard-read; clipboard-write"
					referrerpolicy="same-origin"
					on:error={handleFrameError}
					on:load={bindFrameShortcuts}
				></iframe>
			{/key}
		{/if}

		{#if view.hidden || startupRetrying}
			<div class="surface-state surface-progress" role="status">
				<Spinner className="size-5" />
				<span>{$i18n.t('Loading conversation')}</span>
			</div>
		{:else if view.error}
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
