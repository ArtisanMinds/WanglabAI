import { APP_NAME } from '$lib/constants';
import { type Writable, writable } from 'svelte/store';
import type { ModelConfig } from '$lib/apis';
import type { Banner } from '$lib/types';
import type { Socket } from 'socket.io-client';

import emojiShortCodes from '$lib/emoji-shortcodes.json';

// Backend
export const WEBUI_NAME = writable(APP_NAME);

export const WEBUI_VERSION = writable(null);
export const WEBUI_DEPLOYMENT_ID = writable(null);

export const config: Writable<Config | undefined> = writable(undefined);
export const user: Writable<SessionUser | undefined> = writable(undefined);

// Electron App
export const isApp = writable(false);
export const appInfo = writable(null);
export const appData = writable(null);

export const mobile = writable(false);

export const socket: Writable<null | Socket> = writable(null);
export const activeUserIds: Writable<null | string[]> = writable(null);
export const activeChatIds: Writable<Set<string>> = writable(new Set());
// Finished conversations the user has not opened since: 'failed' or 'unread'. Running state stays in activeChatIds.
export const chatAttention: Writable<Record<string, 'failed' | 'unread'>> = writable({});
export const USAGE_POOL: Writable<null | string[]> = writable(null);

export const theme = writable('system');

export const shortCodesToEmojis = writable(
	Object.entries(emojiShortCodes).reduce((acc, [key, value]) => {
		if (typeof value === 'string') {
			acc[value] = key;
		} else {
			for (const v of value) {
				acc[v] = key;
			}
		}

		return acc;
	}, {})
);

export const chatId = writable('');
export const chatTitle = writable('');
// Confirmed live titles remain current while older list requests finish.
export const chatTitleUpdates = writable<Record<string, string>>({});
// Confirmed activity survives list responses that started before a new prompt.
export const chatUpdatedAtUpdates = writable<Record<string, number>>({});

export const chats = writable(null);
export const pinnedChats = writable([]);
export const tags = writable([]);
export const folders = writable([]);

export const selectedFolder = writable(null);
type FolderChatListItem = {
	id: string;
	[key: string]: unknown;
};

type FolderRefreshHandler = (folderId?: string | null, chat?: FolderChatListItem | null) => unknown;
const folderRefreshHandlers = new Set<FolderRefreshHandler>();

export const registerFolderRefreshHandler = (handler: FolderRefreshHandler) => {
	folderRefreshHandlers.add(handler);
	return () => folderRefreshHandlers.delete(handler);
};

export const refreshFolderChatLists = async (
	folderId?: string | null,
	chat?: FolderChatListItem | null
) => {
	await Promise.all([...folderRefreshHandlers].map((handler) => handler(folderId, chat)));
};

export const models: Writable<Model[]> = writable([]);
export const modelCatalogStatus = writable<'loading' | 'ready' | 'error' | 'unauthorized'>('loading');

export const banners: Writable<Banner[]> = writable([]);

export const settings: Writable<Settings> = writable({});

export const sidebarWidth = writable(260);

export type SettingsModalRequest = {
	tab: string;
	state?: Record<string, unknown> | null;
};

export const showSidebar = writable(false);
export const showSearch = writable(false);
export const showSkillMarket = writable(false);
export const skillMarketSelection = writable<string | null>(null);
export const pendingSkillDraft = writable<import('$lib/utils/skill-market').SkillDraftRequest | null>(null);
export const showSettings: Writable<boolean | string | SettingsModalRequest> = writable(false);
export const showShortcuts = writable(false);
export const showArchivedChats = writable(false);
export const showChangelog = writable(false);

export const showControls = writable(false);
export const showEmbeds = writable(false);
export const showArtifacts = writable(false);

export const artifactCode = writable(null);
export const artifactContents = writable(null);

export const embed = writable(null);

export const scrollPaginationEnabled = writable(false);
export const currentChatPage = writable(1);

export const isLastActiveTab = writable(true);
export const playingNotificationSound = writable(false);

export type Model = OpenAIModel;

type BaseModel = {
	id: string;
	name: string;
	info?: ModelConfig;
	owned_by: 'openai';
};

export interface OpenAIModel extends BaseModel {
	owned_by: 'openai';
	external: boolean;
	source?: string;
	type?: string;
}

export type Settings = {
	version?: string;
	'dsh-context'?: {
		defaultPlacement?: 'all' | 'tab' | 'sidebar' | 'hide';
		defaultGranularity?: 'step' | 'turn';
		defaultTimelineMode?: 'total' | 'delta';
		defaultDeltaBase?: 'step' | 'turn';
		defaultToolSort?: 'size' | 'count' | 'name';
		defaultFileSort?: 'count' | 'lines' | 'latest' | 'path' | 'name';
		sessionPanelCard?: 'show' | 'hide';
	};
	pinnedModels?: string[];
	modelOrder?: string[];
	modelPreferencesVersion?: string;
	enableMessageQueue?: boolean;
	detectArtifacts?: boolean;
	showUpdateToast?: boolean;
	showChangelog?: boolean;
	collapseCodeBlocks?: boolean;
	wrapCodeBlocks?: boolean;
	expandDetails?: boolean;
	chatNotifications?: boolean;
	stylizedPdfExport?: boolean;
	notifications?: any;
	imageCompression?: boolean;
	imageCompressionSize?: any;
	textScale?: number;
	widescreenMode?: boolean;
	chatWidth?: 'standard' | 'wide' | 'full';
	largeTextAsFile?: boolean;
	pastedTextCharacterLimit?: number;
	hapticFeedback?: boolean;
	responseAutoCopy?: any;
	richTextInput?: boolean;
	showFormattingToolbar?: boolean;
	params?: any;
	userLocation?: any;
	splitLargeChunks?(body: any, splitLargeChunks: any): unknown;
	backgroundImageUrl?: string | null;
	landingPageMode?: string;
	iframeSandboxAllowForms?: boolean;
	iframeSandboxAllowSameOrigin?: boolean;
	scrollOnBranchChange?: boolean;
	chatBubble?: boolean;
	copyFormatted?: boolean;
	models?: string[];
	showUsername?: boolean;
	highContrastMode?: boolean;
	title?: TitleSettings;
	showChatTitleInTab?: boolean;
	displayMultiModelResponsesInTabs?: boolean;
	splitLargeDeltas?: boolean;
	chatDirection?: 'LTR' | 'RTL' | 'auto';
	ctrlEnterToSend?: boolean;
	busyEnterBehavior?: 'queue' | 'steer';
	/** `normal` is the stored legacy name of `standard`. */
	transcriptView?: 'compact' | 'standard' | 'detailed' | 'normal';
	renderMarkdownInPreviews?: boolean;
	renderCodeBlocks?: boolean;

	system?: string;
	seed?: number;
	temperature?: string;
	top_k?: string;
	top_p?: string;
};

type TitleSettings = {
	auto?: boolean;
	model?: string;
	modelExternal?: string;
	prompt?: string;
};

export type Config = {
	license_metadata: any;
	onboarding?: boolean;
	user_count?: number;
	status: boolean;
	name: string;
	version: string;
	default_locale: string;
	default_models: string;
	features: {
		auth: boolean;
		auth_trusted_header: boolean;
		enable_api_keys: boolean;
		enable_signup: boolean;
		enable_signup_verify: boolean;
		enable_signup_password_confirmation?: boolean;
		enable_login_form: boolean;
		enable_admin_export: boolean;
		enable_admin_chat_access: boolean;
		enable_admin_analytics: boolean;
		enable_library?: boolean;
		library_visible?: boolean;
		enable_version_update_check: boolean;
		enable_easter_eggs: boolean;
		enable_folders?: boolean;
		enable_user_status?: boolean;
		enable_user_webhooks?: boolean;
	};
	file?: {
		max_size?: number | null;
		max_count?: number | null;
		image_compression?: { width?: number | null; height?: number | null };
	};
	metadata?: {
		auth_logo_position?: 'center' | 'top-right';
		login_footer?: string;
	};
	oauth: {
		providers: {
			[key: string]: string;
		};
	};
	ui?: {
		pending_user_overlay_title?: string;
		pending_user_overlay_content?: string;
	};
	agent?: {
		enabled: boolean;
		workspace_quota_bytes?: number;
		cpu_limit?: number;
		memory_limit?: number;
	};
};

export type SessionUser = {
	permissions: any;
	id: string;
	token?: string;
	email: string;
	name: string;
	role: string;
	profile_image_url: string;
	credit: number;
	is_active?: boolean;
};
