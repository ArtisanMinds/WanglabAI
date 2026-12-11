import type { Readable } from 'svelte/store';
import type { settings } from '$lib/stores';
import { normalizePastedTextLimit } from './pastedText';
import { normalizeTextScale } from './text-scale';

type DshUserSettings = typeof settings extends Readable<infer Value> ? Value : never;
type DshContextPreferences = NonNullable<DshUserSettings['dsh-context']>;

const CONTEXT_DEFAULTS = {
	defaultPlacement: 'all', defaultGranularity: 'step', defaultTimelineMode: 'total',
	defaultDeltaBase: 'step', defaultToolSort: 'count', defaultFileSort: 'lines', sessionPanelCard: 'show'
} as const;

/** Keep the embedded config card within its seven account-owned preferences. */
function contextPreferences(value: unknown): DshContextPreferences {
	if (value === null || typeof value !== 'object' || Array.isArray(value)) return {};
	const v = value as Record<string, unknown>;
	return {
		...(v.defaultPlacement === 'all' || v.defaultPlacement === 'tab' || v.defaultPlacement === 'sidebar' || v.defaultPlacement === 'hide' ? { defaultPlacement: v.defaultPlacement } : {}),
		...(v.defaultGranularity === 'step' || v.defaultGranularity === 'turn' ? { defaultGranularity: v.defaultGranularity } : {}),
		...(v.defaultTimelineMode === 'total' || v.defaultTimelineMode === 'delta' ? { defaultTimelineMode: v.defaultTimelineMode } : {}),
		...(v.defaultDeltaBase === 'step' || v.defaultDeltaBase === 'turn' ? { defaultDeltaBase: v.defaultDeltaBase } : {}),
		...(v.defaultToolSort === 'size' || v.defaultToolSort === 'count' || v.defaultToolSort === 'name' ? { defaultToolSort: v.defaultToolSort } : {}),
		...(v.defaultFileSort === 'count' || v.defaultFileSort === 'lines' || v.defaultFileSort === 'latest' || v.defaultFileSort === 'path' || v.defaultFileSort === 'name' ? { defaultFileSort: v.defaultFileSort } : {}),
		...(v.sessionPanelCard === 'show' || v.sessionPanelCard === 'hide' ? { sessionPanelCard: v.sessionPanelCard } : {})
	};
}

export function dshContextPreferencesMessage(
	event: Pick<MessageEvent, 'origin' | 'source' | 'data'>,
	expectedOrigin: string,
	frameWindow: MessageEventSource | null
): DshContextPreferences | null {
	if (frameWindow === null || !isDshFrameMessage(event, expectedOrigin, frameWindow, 'wangh:dsh:preferences')) return null;
	const preferences = contextPreferences(event.data['dsh-context']);
	return Object.keys(preferences).length > 0 ? preferences : null;
}

/** Both live conversations and read-only inspections receive the same user preferences. */
export const TRANSCRIPT_VIEW_MODES = ['compact', 'standard', 'detailed'] as const;
export type TranscriptViewMode = (typeof TRANSCRIPT_VIEW_MODES)[number];

/** Resolve the stored work-details mode; unset uses compact, legacy `normal` is standard. */
export function normalizeTranscriptView(value: unknown): TranscriptViewMode {
	if (value === 'normal') return 'standard';
	return TRANSCRIPT_VIEW_MODES.includes(value as TranscriptViewMode)
		? (value as TranscriptViewMode)
		: 'compact';
}

export function createDshPreferencesMessage(
	selectedTheme: string,
	preferences: DshUserSettings,
	background: string,
	locale: string
) {
	return {
		type: 'wangh:dsh:preferences' as const,
		'dsh-context': { ...CONTEXT_DEFAULTS, ...contextPreferences(preferences?.['dsh-context']) },
		locale: locale.toLowerCase().startsWith('zh') ? 'zh' as const : 'en' as const,
		theme: selectedTheme,
		textScale: normalizeTextScale(preferences?.textScale),
		highContrastMode: preferences?.highContrastMode ?? false,
		widescreenMode: preferences?.widescreenMode ?? false,
		chatWidth: preferences?.chatWidth ?? (preferences?.widescreenMode ? 'full' : 'standard'),
		ctrlEnterToSend: preferences?.ctrlEnterToSend ?? false,
		largeTextAsFile: preferences?.largeTextAsFile ?? true,
		pastedTextCharacterLimit: normalizePastedTextLimit(preferences?.pastedTextCharacterLimit),
		busyEnterBehavior: preferences?.busyEnterBehavior ?? 'queue',
		transcriptView: normalizeTranscriptView(preferences?.transcriptView),
		wrapCodeBlocks: preferences?.wrapCodeBlocks ?? false,
		collapseCodeBlocks: preferences?.collapseCodeBlocks ?? false,
		renderCodeBlocks: preferences?.renderCodeBlocks ?? false,
		expandDetails: preferences?.expandDetails ?? false,
		renderMarkdownInPreviews: preferences?.renderMarkdownInPreviews ?? true,
		pinnedModels: preferences?.pinnedModels ?? [],
		modelOrder: preferences?.modelOrder ?? [],
		backgroundImageUrl: background
	};
}

/**
 * The native DSH web entry emits this message only after its plugin graph and
 * renderer have mounted.  A document `load` event is intentionally not
 * treated as readiness: an authenticated proxy can successfully load an HTML
 * error page (401/403/5xx) as well.
 */
export const DSH_READY_MESSAGE = 'wangh:dsh:ready';
/** The projection and activation wire contract understood by this frontend release. */
export const DSH_WIRE_VERSION = 'rc1';

/** Restore a resident surface immediately unless a previous response proved its wire incompatible. */
export async function recoverDshRuntimeConnection<T>(
	compatible: boolean,
	restore: () => void,
	readVersion: () => Promise<T>
): Promise<T | null> {
	if (compatible) restore();
	try {
		return await readVersion();
	} catch {
		return null;
	}
}
export const DSH_RUNTIME_STATE_MESSAGE = 'wangh:dsh:runtime-state';
export const DSH_PROMPT_ACCEPTED_MESSAGE = 'wangh:dsh:prompt-accepted';
export const DSH_CHAT_REBIND_MESSAGE = 'wangh:dsh:chat-rebind';
export const DSH_CHAT_REBOUND_MESSAGE = 'wangh:dsh:chat-rebound';
export const DSH_CHAT_TITLE_MESSAGE = 'wangh:dsh:chat-title';
export const DSH_CHAT_FORKED_MESSAGE = 'wangh:dsh:chat-forked';
export const DSH_MODEL_SELECTED_MESSAGE = 'wangh:dsh:model-selected';
export const DSH_OPEN_PANEL_MESSAGE = 'wangh:dsh:open-panel';
export const DSH_PPTX_PREVIEW_REQUEST_MESSAGE = 'wangh:dsh:pptx-preview-request';
export const DSH_PPTX_PREVIEW_RESULT_MESSAGE = 'wangh:dsh:pptx-preview-result';
export const DSH_DOCX_PREVIEW_REQUEST_MESSAGE = 'wangh:dsh:docx-preview-request';
export const DSH_DOCX_PREVIEW_RESULT_MESSAGE = 'wangh:dsh:docx-preview-result';
export const DSH_WORKSPACE_BOUND_MESSAGE = 'wangh:dsh:workspace-bound';
export const DSH_CREATE_FOLDER_MESSAGE = 'wangh:dsh:create-folder';
export const DSH_NOTIFICATION_MESSAGE = 'wangh:dsh:completion-notification';

/** Route the embedded plugin's current-session completion through the host notification owner. */
export function dshCompletionNotification(
	event: Pick<MessageEvent, 'origin' | 'source' | 'data'>,
	origin: string,
	frame: Window | null,
	chatId: string,
	sessionId: string | null
) {
	if (!isDshFrameMessage(event, origin, frame, DSH_NOTIFICATION_MESSAGE) ||
		!chatId || sessionId === null || event.data.sessionId !== sessionId) return null;
	const { turn, title, body, reason } = event.data;
	if (!Number.isSafeInteger(turn) || turn < 1 || typeof title !== 'string' ||
		typeof body !== 'string' || !['completed', 'error', 'aborted', 'blocked', 'max-tokens'].includes(reason)) return null;
	return {
		chat_id: chatId,
		data: {
			type: 'chat:completion',
			data: {
				done: true, notification_id: `dsh:${sessionId}:${turn}`,
				content: body, finish_reason: reason,
				...(event.data.requireInteraction === true ? { requireInteraction: true } : {})
			}
		}
	};
}

export type DshPanel = 'workspace' | 'terminal' | 'sidebar';

/** Open the host folder dialog only for the active conversation frame. */
export function isDshCreateFolderMessage(
	event: Pick<MessageEvent, 'origin' | 'source' | 'data'>,
	origin: string,
	frame: Window | null,
	chatId: string,
	sessionId: string | null
): boolean {
	return isDshFrameMessage(event, origin, frame, DSH_CREATE_FOLDER_MESSAGE) &&
		chatId !== '' && sessionId !== null &&
		event.data.chatId === chatId && event.data.sessionId === sessionId;
}

const DSH_PPTX_MAX_BYTES = 50 * 1024 * 1024;
const DSH_PPTX_MAX_SLIDES = 500;
const DSH_DOCX_MAX_BYTES = 50 * 1024 * 1024;
const DSH_DOCX_MAX_HTML = 50 * 1024 * 1024;
const DSH_BRIDGE_ID = /^[A-Za-z0-9._:-]{1,128}$/;

/** Accept runtime initialization state only from the mounted conversation frame. */
export function dshRuntimeStateMessage(
	event: Pick<MessageEvent, 'origin' | 'source' | 'data'>,
	origin: string,
	frame: Window | null
): { sessionId: string; ready: boolean; error?: string; recoverable?: boolean;
	chatId?: string; workspaceRoot?: string; agentPreset?: string;
	imageGeneration?: { resolution: '1K' | '2K' | '4K'; aspectRatio: string } } | null {
	if (!isDshFrameMessage(event, origin, frame, DSH_RUNTIME_STATE_MESSAGE)) return null;
	const data = event.data;
	if (typeof data.sessionId !== 'string' || !DSH_BRIDGE_ID.test(data.sessionId) ||
		typeof data.ready !== 'boolean' || (!data.ready && typeof data.error !== 'string')) return null;
	if (data.recoverable === true && (data.ready || typeof data.chatId !== 'string' ||
		!DSH_BRIDGE_ID.test(data.chatId) || typeof data.workspaceRoot !== 'string' ||
		data.workspaceRoot.trim() === '')) return null;
	if (data.agentPreset !== undefined && (typeof data.agentPreset !== 'string' ||
		!DSH_BRIDGE_ID.test(data.agentPreset))) return null;
	if (data.imageGeneration !== undefined && (typeof data.imageGeneration !== 'object' ||
		data.imageGeneration === null || !['1K', '2K', '4K'].includes(data.imageGeneration.resolution) ||
		typeof data.imageGeneration.aspectRatio !== 'string' || data.imageGeneration.aspectRatio.length > 16 ||
		data.imageGeneration.aspectRatio.trim() === '')) return null;
	return { sessionId: data.sessionId, ready: data.ready,
		...(!data.ready ? { error: data.error } : {}),
		...(data.agentPreset !== undefined ? { agentPreset: data.agentPreset } : {}),
		...(data.imageGeneration !== undefined ? { imageGeneration: {
			resolution: data.imageGeneration.resolution, aspectRatio: data.imageGeneration.aspectRatio
		} } : {}),
		...(data.recoverable === true ? {
			recoverable: true, chatId: data.chatId, workspaceRoot: data.workspaceRoot
		} : {}) };

}

/** Accept a persisted branch navigation only from the current conversation frame. */
export function dshChatForkedMessage(
	event: Pick<MessageEvent, 'origin' | 'source' | 'data'>,
	origin: string,
	frame: Window | null,
	sessionId: string | null
): string | null {
	if (!isDshFrameMessage(event, origin, frame, DSH_CHAT_FORKED_MESSAGE)) return null;
	const data = event.data;
	return sessionId !== null && data.sessionId === sessionId &&
		typeof data.chatId === 'string' && DSH_BRIDGE_ID.test(data.chatId) &&
		data.chatId !== sessionId ? data.chatId : null;
}

export interface DshPptxPreviewRequest {
	type: typeof DSH_PPTX_PREVIEW_REQUEST_MESSAGE;
	requestId: string;
	sessionId: string;
	workspaceRoot: string;
	attachmentId?: string;
	path: string;
	buffer: ArrayBuffer;
}

export interface DshDocxPreviewRequest {
	type: typeof DSH_DOCX_PREVIEW_REQUEST_MESSAGE;
	requestId: string;
	sessionId: string;
	workspaceRoot: string;
	attachmentId?: string;
	path: string;
	buffer: ArrayBuffer;
}

export interface DshWorkspaceBinding {
  modelDirectoryCacheKey?: string;
  modelDirectoryRevision?: string;
	projectId: number | null;
	/** Native OpenWebUI folder containing this conversation, when a project owns one. */
	folderId?: string | null;
	root: string;
	locked: boolean;
	chatId: string;
	sessionId: string;
	chatPath: string;
	folders: Array<{
		id: string;
		name: string;
		parentId: string | null;
		projectId: number | null;
		root?: string;
		label?: string;
	}>;
	label?: string;
}

export interface DshDraftWorkspaceTarget {
	chatId: string;
	modelId: string;
	projectId: number | null;
	folderId: string | null;
}

export interface DshWorkspaceSelection {
	projectId: number | null;
	folderId: string | null;
}

/** Serialize draft workspace changes and apply only the latest selected folder. */
export class DshDraftWorkspaceSelection {
	private pending: { chatId: string; selection: DshWorkspaceSelection } | null = null;
	private running: Promise<void> | null = null;
	private controller: AbortController | null = null;
	private binding: DshWorkspaceBinding | null = null;
	private generation = 0;
	private uncertain = false;

	constructor(private readonly options: {
		current: () => DshDraftWorkspaceTarget | null;
		bind: (target: DshDraftWorkspaceTarget, selection: DshWorkspaceSelection, signal: AbortSignal) => Promise<DshWorkspaceBinding>;
		bound: (binding: DshWorkspaceBinding) => void;
		failed: () => void;
	}) {}

	/** Queue the latest folder without replacing the current draft. */
	select(selection: DshWorkspaceSelection): Promise<void> {
		const target = this.options.current();
		if (target === null) return Promise.resolve();
		this.pending = { chatId: target.chatId, selection };
		if (this.running !== null) return this.running;
		const generation = this.generation;
		this.running = Promise.resolve().then(() => this.drain(generation)).finally(() => {
			if (generation !== this.generation) return;
			this.running = null;
			if (this.pending !== null) return this.select(this.pending.selection);
		});
		return this.running;
	}

	/** Retire work when navigation or the first accepted prompt changes its owner. */
	reset(): void {
		this.generation++;
		this.controller?.abort();
		this.controller = null;
		this.pending = null;
		this.running = null;
		this.binding = null;
		this.uncertain = false;
	}

	private async drain(generation: number): Promise<void> {
		while (generation === this.generation && this.pending !== null) {
			const next = this.pending;
			this.pending = null;
			const target = this.options.current();
			if (target === null || target.chatId !== next.chatId) return;
			const current = this.binding?.chatId === target.chatId ? this.binding : target;
			if (!this.uncertain && (current.folderId ?? null) === next.selection.folderId && current.projectId === next.selection.projectId) continue;
			const controller = new AbortController();
			this.controller = controller;
			try {
				const binding = await this.options.bind(target, next.selection, controller.signal);
				if (generation !== this.generation || controller.signal.aborted || this.options.current()?.chatId !== target.chatId) return;
				if (binding.chatId !== target.chatId) throw new Error('Invalid workspace binding');
				this.binding = binding;
				this.uncertain = false;
				const pending = this.pending as { chatId: string; selection: DshWorkspaceSelection } | null;
				if (pending === null || (pending.selection.folderId === next.selection.folderId && pending.selection.projectId === next.selection.projectId)) {
					this.options.bound(binding);
					this.binding = null;
				}
			} catch {
				if (generation !== this.generation || controller.signal.aborted || this.options.current()?.chatId !== target.chatId) return;
				this.uncertain = true;
				if (this.pending === null) this.options.failed();
			} finally {
				if (this.controller === controller) this.controller = null;
			}
		}
	}
}

export interface DshChatRebindRequest {
	type: typeof DSH_CHAT_REBIND_MESSAGE;
	requestId: string;
	basePath: string;
	sessionId: string;
	workspaceRoot: string;
	modelId: string;
	isImageModel: boolean;
	chatTitle: string | null;
	replacesSessionId?: string;
	workspace: DshWorkspaceBinding;
}

/** Validate the chat-scoped workspace response before crossing into DSH. */
export function parseDshWorkspaceBinding(value: unknown): DshWorkspaceBinding | null {
	if (typeof value !== 'object' || value === null) return null;
	const binding = value as Partial<DshWorkspaceBinding>;
	if (
		binding.folderId !== undefined &&
		binding.folderId !== null &&
		(typeof binding.folderId !== 'string' || binding.folderId.trim() === '')
	) {
		return null;
	}
	if (
		(binding.projectId !== null && !Number.isSafeInteger(binding.projectId)) ||
		typeof binding.root !== 'string' ||
		canonicalBridgePath(binding.root) === null ||
		typeof binding.locked !== 'boolean' ||
		typeof binding.chatId !== 'string' ||
		!DSH_BRIDGE_ID.test(binding.chatId) ||
		typeof binding.sessionId !== 'string' ||
		!DSH_BRIDGE_ID.test(binding.sessionId) ||
		typeof binding.chatPath !== 'string' ||
		!binding.chatPath.startsWith('/') ||
		!Array.isArray(binding.folders)
	) {
		return null;
	}
	const folders = binding.folders.filter(
		(folder) =>
			typeof folder === 'object' &&
			folder !== null &&
			typeof folder.id === 'string' &&
			typeof folder.name === 'string' &&
			(folder.parentId === null || typeof folder.parentId === 'string') &&
			(folder.projectId === null || Number.isSafeInteger(folder.projectId))
	);
	if (folders.length !== binding.folders.length) return null;
	return {
		projectId: binding.projectId,
		...(binding.folderId === undefined ? {} : { folderId: binding.folderId }),
		root: binding.root,
		locked: binding.locked,
		chatId: binding.chatId,
		sessionId: binding.sessionId,
		chatPath: binding.chatPath,
		folders,
		...(typeof binding.modelDirectoryCacheKey === 'string' && binding.modelDirectoryCacheKey.trim() !== ''
			&& typeof binding.modelDirectoryRevision === 'string' && binding.modelDirectoryRevision.trim() !== ''
			? { modelDirectoryCacheKey: binding.modelDirectoryCacheKey, modelDirectoryRevision: binding.modelDirectoryRevision }
			: {}),
		...(typeof binding.label === 'string' && binding.label.trim() !== ''
			? { label: binding.label }
			: {})
	};
}

export type DshPptxPreviewResult =
	| {
			type: typeof DSH_PPTX_PREVIEW_RESULT_MESSAGE;
			requestId: string;
			sessionId: string;
			path: string;
			ok: true;
			slides: string[];
			width: number;
			height: number;
	  }
	| {
			type: typeof DSH_PPTX_PREVIEW_RESULT_MESSAGE;
			requestId: string;
			sessionId: string;
			path: string;
			ok: false;
			code: 'busy' | 'render-failed';
	  };

export interface DshDocxPreviewContent {
	html: string;
	images: Array<{ mediaType: string; buffer: ArrayBuffer }>;
}

export type DshDocxPreviewResult =
	| {
			type: typeof DSH_DOCX_PREVIEW_RESULT_MESSAGE;
			requestId: string;
			sessionId: string;
			path: string;
			ok: true;
			html: string;
			images: DshDocxPreviewContent['images'];
	  }
	| {
			type: typeof DSH_DOCX_PREVIEW_RESULT_MESSAGE;
			requestId: string;
			sessionId: string;
			path: string;
			ok: false;
			code: 'busy' | 'render-failed';
	  };

function canonicalBridgePath(value: unknown): string | null {
	if (
		typeof value !== 'string' ||
		value.length === 0 ||
		value.length > 4096 ||
		value.includes('\0')
	) {
		return null;
	}
	const slash = value.replaceAll('\\', '/');
	const drive = /^[A-Za-z]:\//.exec(slash)?.[0].slice(0, 2).toLowerCase();
	if (!slash.startsWith('/') && drive === undefined) return null;
	const body = drive === undefined ? slash : slash.slice(2);
	const parts = body.split('/').filter(Boolean);
	if (parts.some((part) => part === '.' || part === '..')) return null;
	const normalized = `/${parts.join('/')}`;
	return drive === undefined ? normalized : `${drive}${normalized}`;
}

function bridgePathInside(root: unknown, path: unknown): path is string {
	const cleanRoot = canonicalBridgePath(root);
	const cleanPath = canonicalBridgePath(path);
	if (cleanRoot === null || cleanPath === null) return false;
	const windows = /^[a-z]:\//.test(cleanRoot);
	const left = windows ? cleanRoot.toLowerCase() : cleanRoot;
	const right = windows ? cleanPath.toLowerCase() : cleanPath;
	return left === '/' ? right.startsWith('/') : right === left || right.startsWith(`${left}/`);
}

/** Read the server-confirmed session/root after an in-frame Workspace switch. */
export function dshWorkspaceBindingMessage(
	event: Pick<MessageEvent, 'origin' | 'source' | 'data'>,
	expectedOrigin: string,
	frameWindow: MessageEventSource | null
): { sessionId: string; workspaceRoot: string; folderId?: string | null } | null {
	if (!isDshFrameMessage(event, expectedOrigin, frameWindow, DSH_WORKSPACE_BOUND_MESSAGE)) {
		return null;
	}
	const data = event.data as { sessionId?: unknown; workspaceRoot?: unknown; folderId?: unknown };
	if (
		typeof data.sessionId !== 'string' ||
		!DSH_BRIDGE_ID.test(data.sessionId) ||
		canonicalBridgePath(data.workspaceRoot) === null ||
		(data.folderId !== undefined &&
			data.folderId !== null &&
			(typeof data.folderId !== 'string' || data.folderId.trim() === ''))
	) {
		return null;
	}
	return {
		sessionId: data.sessionId,
		workspaceRoot: data.workspaceRoot as string,
		...(data.folderId === undefined ? {} : { folderId: data.folderId as string | null })
	};
}

/** Parse the selected model published by the active embedded DSH document. */
export function dshModelSelectedMessage(
	event: Pick<MessageEvent, 'origin' | 'source' | 'data'>,
	expectedOrigin: string,
	frameWindow: MessageEventSource | null,
	expectedSessionId: string | null
): string | null {
	if (!isDshFrameMessage(event, expectedOrigin, frameWindow, DSH_MODEL_SELECTED_MESSAGE)) {
		return null;
	}
	if (expectedSessionId === null || event.data.sessionId !== expectedSessionId) return null;
	const modelId = (event.data as { modelId?: unknown }).modelId;
	return typeof modelId === 'string' && modelId.trim() !== '' ? modelId : null;
}

function validPreviewFile(root: unknown, path: string, attachmentId: unknown): boolean {
	if (attachmentId === undefined) return bridgePathInside(root, path);
	return typeof attachmentId === 'string' && DSH_BRIDGE_ID.test(attachmentId) &&
		canonicalBridgePath(root) !== null && path.length > 0 && !/[\\/\u0000]/.test(path);
}

/** Parse one bounded Workspace or cached PPTX from the active same-origin DSH frame. */
export function dshPptxPreviewRequest(
	event: Pick<MessageEvent, 'origin' | 'source' | 'data'>,
	expectedOrigin: string,
	frameWindow: MessageEventSource | null,
	expected?: Readonly<{ sessionId?: string; workspaceRoot?: string }>
): DshPptxPreviewRequest | null {
	if (!isDshFrameMessage(event, expectedOrigin, frameWindow, DSH_PPTX_PREVIEW_REQUEST_MESSAGE)) {
		return null;
	}
	const data = event.data as Partial<DshPptxPreviewRequest>;
	if (
		typeof data.requestId !== 'string' ||
		!DSH_BRIDGE_ID.test(data.requestId) ||
		typeof data.sessionId !== 'string' ||
		!DSH_BRIDGE_ID.test(data.sessionId) ||
		(expected?.sessionId !== undefined && data.sessionId !== expected.sessionId) ||
		typeof data.path !== 'string' ||
		!data.path.toLowerCase().endsWith('.pptx') ||
		!validPreviewFile(data.workspaceRoot, data.path, data.attachmentId) ||
		(expected?.workspaceRoot !== undefined && data.workspaceRoot !== expected.workspaceRoot) ||
		!(data.buffer instanceof ArrayBuffer) ||
		data.buffer.byteLength === 0 ||
		data.buffer.byteLength > DSH_PPTX_MAX_BYTES
	) {
		return null;
	}
	return {
		type: DSH_PPTX_PREVIEW_REQUEST_MESSAGE,
		requestId: data.requestId,
		sessionId: data.sessionId,
		workspaceRoot: data.workspaceRoot as string,
		...(data.attachmentId === undefined ? {} : { attachmentId: data.attachmentId }),
		path: data.path,
		buffer: data.buffer
	};
}

/** Render a validated request while keeping converter failures off the bridge. */
export async function renderDshPptxPreview(
	request: DshPptxPreviewRequest,
	render: (buffer: ArrayBuffer) => Promise<{ images: string[]; width: number; height: number }>
): Promise<DshPptxPreviewResult> {
	const base = {
		type: DSH_PPTX_PREVIEW_RESULT_MESSAGE,
		requestId: request.requestId,
		sessionId: request.sessionId,
		path: request.path
	} as const;
	try {
		const output = await render(request.buffer);
		if (
			!Number.isFinite(output.width) ||
			!Number.isFinite(output.height) ||
			output.width <= 0 ||
			output.height <= 0 ||
			output.images.length === 0 ||
			output.images.length > DSH_PPTX_MAX_SLIDES ||
			!output.images.every(
				(slide) => typeof slide === 'string' && slide.startsWith('data:image/png;base64,')
			)
		) {
			throw new Error('invalid PPTX preview output');
		}
		return {
			...base,
			ok: true,
			slides: output.images,
			width: output.width,
			height: output.height
		};
	} catch {
		return { ...base, ok: false, code: 'render-failed' };
	}
}

/** Parse one bounded Workspace or cached DOCX from the active same-origin DSH frame. */
export function dshDocxPreviewRequest(
	event: Pick<MessageEvent, 'origin' | 'source' | 'data'>,
	expectedOrigin: string,
	frameWindow: MessageEventSource | null,
	expected?: Readonly<{ sessionId?: string; workspaceRoot?: string }>
): DshDocxPreviewRequest | null {
	if (!isDshFrameMessage(event, expectedOrigin, frameWindow, DSH_DOCX_PREVIEW_REQUEST_MESSAGE)) {
		return null;
	}
	const data = event.data as Partial<DshDocxPreviewRequest>;
	if (
		typeof data.requestId !== 'string' ||
		!DSH_BRIDGE_ID.test(data.requestId) ||
		typeof data.sessionId !== 'string' ||
		!DSH_BRIDGE_ID.test(data.sessionId) ||
		(expected?.sessionId !== undefined && data.sessionId !== expected.sessionId) ||
		typeof data.path !== 'string' ||
		!data.path.toLowerCase().endsWith('.docx') ||
		!validPreviewFile(data.workspaceRoot, data.path, data.attachmentId) ||
		(expected?.workspaceRoot !== undefined && data.workspaceRoot !== expected.workspaceRoot) ||
		!(data.buffer instanceof ArrayBuffer) ||
		data.buffer.byteLength === 0 ||
		data.buffer.byteLength > DSH_DOCX_MAX_BYTES
	) {
		return null;
	}
	return {
		type: DSH_DOCX_PREVIEW_REQUEST_MESSAGE,
		requestId: data.requestId,
		sessionId: data.sessionId,
		workspaceRoot: data.workspaceRoot as string,
		...(data.attachmentId === undefined ? {} : { attachmentId: data.attachmentId }),
		path: data.path,
		buffer: data.buffer
	};
}

/** Convert a validated DOCX request into bounded, sanitized HTML. */
export async function renderDshDocxPreview(
	request: DshDocxPreviewRequest,
	render: (buffer: ArrayBuffer) => Promise<DshDocxPreviewContent>
): Promise<DshDocxPreviewResult> {
	const base = {
		type: DSH_DOCX_PREVIEW_RESULT_MESSAGE,
		requestId: request.requestId,
		sessionId: request.sessionId,
		path: request.path
	} as const;
	try {
		const { html, images } = await render(request.buffer);
		if (typeof html !== 'string' || html.length > DSH_DOCX_MAX_HTML) {
			throw new Error('invalid DOCX preview output');
		}
		if (images.length > 512 || images.reduce((size, image) => size + image.buffer.byteLength, 0) > DSH_DOCX_MAX_BYTES) {
			throw new Error('DOCX preview images exceed the preview limit');
		}
		return { ...base, ok: true, html, images };
	} catch {
		return { ...base, ok: false, code: 'render-failed' };
	}
}

/** One resident DSH document, its current chat target, and bootstrap URL. */
export interface DshSurfaceLocation {
	chatId: string;
	locale: 'en' | 'zh';
	url: string;
}

/**
 * Resolve the resident iframe document. Chat and Workspace changes retarget
 * the loaded runtime; model selection stays inside DSH and language changes
 * arrive through the existing preference message. A null location starts a fresh document.
 */
export function resolveDshSurfaceLocation(
	current: Readonly<DshSurfaceLocation> | null,
	request: Readonly<{
		apiBaseUrl: string;
		chatId: string;
		modelId: string;
		projectId?: number | null;
		folderId?: string | null;
		locale: string;
	}>
): DshSurfaceLocation {
	const locale = request.locale.toLowerCase().startsWith('zh') ? 'zh' : 'en';
	if (current !== null) {
		return current.chatId === request.chatId && current.locale === locale
			? current
			: { ...current, chatId: request.chatId, locale };
	}
	const query = `locale=${locale}${
		request.modelId ? `&model=${encodeURIComponent(request.modelId)}` : ''
	}${
		request.projectId !== undefined && request.projectId !== null
			? `&projectId=${encodeURIComponent(request.projectId)}`
			: ''
	}${
		request.folderId !== undefined && request.folderId !== null && request.folderId !== ''
			? `&folderId=${encodeURIComponent(request.folderId)}`
			: ''
	}`;
	return {
		chatId: request.chatId,
		locale,
		url: `${request.apiBaseUrl}/wanglab/dsh/chats/${encodeURIComponent(request.chatId)}/?${query}`
	};
}

/** Host lifecycle facts that decide what covers the conversation frame. */
export interface DshSurfaceViewState {
	navigationPending: boolean;
	phase: 'starting' | 'loading' | 'ready' | 'error';
	errorAction: 'retry' | 'refresh' | 'signin';
	workspaceRebinding: boolean;
	chatId: string;
	boundChatId: string;
	frameSessionId: string | null;
	rebindSessionId: string;
}

/** What the host shows over the conversation frame. */
export interface DshSurfaceView {
	/** The frame shows no usable conversation and is covered by the progress state. */
	hidden: boolean;
	/** The frame ignores input. */
	inert: boolean;
	/** The error panel replaces the frame. */
	error: boolean;
}

/**
 * Decide frame coverage. A frame still showing the bound chat stays visible and
 * interactive while the host reconnects the same Session, so its draft, scroll
 * position, and the in-conversation connection state remain in use. Only another
 * chat, another Session, a first load, or a fatal error covers it.
 * @param state - Current host lifecycle facts.
 * @returns Frame visibility, input, and error-panel state.
 */
export function dshSurfaceView(state: Readonly<DshSurfaceViewState>): DshSurfaceView {
	const resident =
		!state.navigationPending &&
		state.frameSessionId !== null &&
		state.boundChatId !== '' &&
		state.boundChatId === state.chatId &&
		(state.rebindSessionId === '' || state.rebindSessionId === state.frameSessionId);
	const reconnecting =
		resident &&
		!state.workspaceRebinding &&
		(state.phase === 'loading' || (state.phase === 'error' && state.errorAction === 'retry'));
	const hidden =
		!reconnecting &&
		(state.navigationPending ||
			state.phase === 'starting' ||
			(state.phase === 'loading' && !state.workspaceRebinding) ||
			(state.phase === 'ready' && state.boundChatId !== state.chatId));
	return {
		hidden,
		inert: hidden || state.workspaceRebinding,
		error: !hidden && !reconnecting && state.phase === 'error'
	};
}

export function isDshReadyMessage(
	event: Pick<MessageEvent, 'origin' | 'source' | 'data'>,
	expectedOrigin: string,
	frameWindow: MessageEventSource | null
): boolean {
	return isDshFrameMessage(event, expectedOrigin, frameWindow, DSH_READY_MESSAGE);
}

export function isDshFrameMessage(
	event: Pick<MessageEvent, 'origin' | 'source' | 'data'>,
	expectedOrigin: string,
	frameWindow: MessageEventSource | null,
	expectedType: string
): boolean {
	if (event.origin !== expectedOrigin || event.source !== frameWindow) return false;
	const data = event.data;
	return (
		typeof data === 'object' && data !== null && (data as { type?: unknown }).type === expectedType
	);
}
