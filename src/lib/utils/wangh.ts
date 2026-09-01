export const DSH_AGENT_PRESETS = ['minimal', 'standard'] as const;
export type DshAgentPreset = (typeof DSH_AGENT_PRESETS)[number];

/** Native sidebar metadata key for folders projected from WangH projects. */
export const WANGH_PROJECT_FOLDER_KEY = 'wanglab_project_id';

/** Resolve a WangH project folder without adopting ordinary user folders. */
export const wanghProjectIdFromFolder = (folder: unknown): number | null => {
	if (!folder || typeof folder !== 'object' || Array.isArray(folder)) return null;
	const meta = (folder as { meta?: unknown }).meta;
	if (!meta || typeof meta !== 'object' || Array.isArray(meta)) return null;
	const value = (meta as Record<string, unknown>)[WANGH_PROJECT_FOLDER_KEY];
	if (value === null || value === undefined || typeof value === 'boolean') return null;
	const projectId = Number(value);
	return Number.isSafeInteger(projectId) && projectId > 0 ? projectId : null;
};

/** Return the native Folder id only for a folder projected from a WangH project. */
export const wanghFolderIdFromFolder = (folder: unknown): string | null => {
	if (wanghProjectIdFromFolder(folder) === null || !folder || typeof folder !== 'object') return null;
	const id = (folder as { id?: unknown }).id;
	return typeof id === 'string' && id.trim() !== '' ? id : null;
};

type ChatModelChoice = {
	id?: unknown;
	info?: unknown;
	type?: unknown;
};

/** Validate one canonical public mode. Invalid data is a protocol error. */
export const normalizeDshAgentPreset = (value: unknown): DshAgentPreset => {
	const candidate = String(value ?? '')
		.trim()
		.toLowerCase();
	if (!DSH_AGENT_PRESETS.includes(candidate as DshAgentPreset)) {
		throw new Error(`Unsupported DSH agent preset: ${String(value ?? '')}`);
	}
	return candidate as DshAgentPreset;
};

/**
 * Resolve the mode for a new project-bound conversation. A project default is
 * an explicit product choice and takes precedence over the per-browser
 * preference; existing sessions keep their persisted DSH preset instead.
 */
export const resolveNewChatAgentPreset = (projectDefault: unknown): DshAgentPreset => {
	if (projectDefault === undefined || projectDefault === null || projectDefault === '') {
		return 'standard';
	}
	return normalizeDshAgentPreset(projectDefault);
};

export const hasHarnessConversationStarted = (history: unknown): boolean => {
	if (!history || typeof history !== 'object') return false;
	const messages = (history as { messages?: unknown }).messages;
	if (!messages || typeof messages !== 'object' || Array.isArray(messages)) return false;

	return Object.values(messages).some((message) => {
		if (!message || typeof message !== 'object') return false;
		const role = (message as { role?: unknown }).role;
		return role === 'user' || role === 'assistant';
	});
};

/** A second New Chat click on the untouched native draft keeps the resident runtime. */
export const shouldReuseBlankDshDraft = (
	dshActive: boolean,
	chatId: string,
	draftId: string,
	history: { messages: Record<string, unknown>; currentId: string | null }
): boolean =>
	dshActive &&
	chatId === '' &&
	draftId !== '' &&
	history.currentId === null &&
	Object.keys(history.messages).length === 0;

/**
 * Decide whether a persisted chat belongs to the DSH conversation surface.
 *
 * `agentPreset` is deliberately not considered here: the drawing compatibility
 * surface stores the same field for the mode selector, but it has no DSH
 * session. Native DSH chats persist an explicit surface/session marker, so the
 * client never guesses ownership from the selected model or AgentSession rows.
 */
export const isDshBoundChat = (chatContent: unknown): boolean => {
	const payload =
		chatContent && typeof chatContent === 'object' && !Array.isArray(chatContent)
			? (chatContent as Record<string, unknown>)
			: {};
	const explicitBinding =
		payload.wangh_surface === 'dsh' ||
		payload.wanghSurface === 'dsh' ||
		(typeof payload.harness_session_id === 'string' &&
			payload.harness_session_id.trim().length > 0) ||
		(typeof payload.dsh_session_id === 'string' && payload.dsh_session_id.trim().length > 0);

	return explicitBinding;
};

const modelIds = (value: unknown): string[] => {
	if (!Array.isArray(value)) return [];
	return [...new Set(value.map((id) => String(id ?? '').trim()).filter(Boolean))];
};

const isDrawingModelChoice = (model: ChatModelChoice): boolean => {
	const info = model?.info as
		| { meta?: { capabilities?: { is_image_model?: unknown } } }
		| null
		| undefined;
	return Boolean(
		info?.meta?.capabilities?.is_image_model === true ||
			['image', 'image_generation'].includes(String(model?.type ?? ''))
	);
};

/**
 * Resolve a blank conversation without waiting for the full administrator
 * model directory. Drawing is the exceptional compatibility surface and must
 * be positively identified by a complete catalog match; every pending or
 * ordinary conversational selection can boot the native DSH iframe at once.
 */
export const resolveBlankChatSurface = (
	selected: unknown,
	availableModels: ChatModelChoice[]
): 'dsh' | 'drawing' => {
	const requestedIds = modelIds(selected);
	if (requestedIds.length === 0) return 'dsh';

	const byId = new Map(
		availableModels.map((model) => [String(model?.id ?? '').trim(), model] as const)
	);
	const resolved = requestedIds.map((id) => byId.get(id)).filter(Boolean) as ChatModelChoice[];
	return resolved.length === requestedIds.length && resolved.every(isDrawingModelChoice)
		? 'drawing'
		: 'dsh';
};

/**
 * Resolve a blank chat's model without discarding its preference while the
 * asynchronously loaded model catalog is still empty.
 */
export const resolveNewChatModelSelection = (
	preferred: unknown,
	availableModels: ChatModelChoice[],
	defaults: unknown = []
): string[] => {
	const preferredIds = modelIds(preferred);
	const defaultIds = modelIds(defaults);
	const availableIds = availableModels
		.filter((model) => {
			const info = model?.info as { meta?: { hidden?: boolean } } | null | undefined;
			return !(info?.meta?.hidden ?? false);
		})
		.map((model) => String(model?.id ?? '').trim())
		.filter(Boolean);

	// Model discovery is detached from the application shell. Keeping these
	// ids lets Chat.svelte resolve the intended DSH/drawing surface as soon as
	// the catalog arrives instead of replacing the preference with an empty id.
	if (availableIds.length === 0) {
		const pending = preferredIds.length > 0 ? preferredIds : defaultIds;
		return pending.length > 0 ? pending : [''];
	}

	const available = new Set(availableIds);
	const resolvedPreferred = preferredIds.filter((id) => available.has(id));
	if (resolvedPreferred.length > 0) return resolvedPreferred;

	const resolvedDefaults = defaultIds.filter((id) => available.has(id));
	if (resolvedDefaults.length > 0) return resolvedDefaults;

	return [availableIds[0]];
};
