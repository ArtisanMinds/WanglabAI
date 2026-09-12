export const DSH_AGENT_PRESETS = ['minimal', 'standard'] as const;
export type DshAgentPreset = (typeof DSH_AGENT_PRESETS)[number];

/** Native sidebar metadata key for folders projected from WangH projects. */
export const WANGH_PROJECT_FOLDER_KEY = 'wanglab_project_id';

/** Resolve the storage project of a directory bookmark or legacy project folder. */
export const wanghProjectIdFromFolder = (folder: unknown): number | null => {
	if (!folder || typeof folder !== 'object' || Array.isArray(folder)) return null;
	const meta = (folder as { meta?: unknown }).meta;
	if (!meta || typeof meta !== 'object' || Array.isArray(meta)) return null;
	const metadata = meta as Record<string, unknown>;
	const value = metadata.workspace_project_id ?? metadata[WANGH_PROJECT_FOLDER_KEY];
	if (value === null || value === undefined || typeof value === 'boolean') return null;
	const projectId = Number(value);
	return Number.isSafeInteger(projectId) && projectId > 0 ? projectId : null;
};

/** Return the id of any native OpenWebUI Folder selected for a conversation. */
export const wanghFolderIdFromFolder = (folder: unknown): string | null => {
	if (!folder || typeof folder !== 'object' || Array.isArray(folder)) return null;
	const id = (folder as { id?: unknown }).id;
	return typeof id === 'string' && id.trim() !== '' ? id : null;
};

type ChatModelChoice = {
	id?: unknown;
	info?: unknown;
	type?: unknown;
	is_active?: unknown;
	urlIdx?: unknown;
	catalogModelId?: unknown;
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

	// Preserve the selected id while model discovery completes.
	if (availableModels.length === 0) {
		const pending = preferredIds.length > 0 ? preferredIds : defaultIds;
		return pending.length > 0 ? pending : [''];
	}

	const managedModels = availableModels.filter((model) => {
		const id = String(model?.id ?? '').trim();
		const info = model?.info as
			| { id?: unknown; is_active?: unknown; meta?: { hidden?: boolean } }
			| null
			| undefined;
		return (
			id !== '' &&
			info?.id === id &&
			model.is_active !== false &&
			info.is_active !== false &&
			!info.meta?.hidden &&
			typeof model.urlIdx === 'number' &&
			Number.isInteger(model.urlIdx) &&
			model.urlIdx >= 0
		);
	});
	const availableIds = managedModels.map((model) => String(model.id).trim());
	const available = new Set(availableIds);
	const resolveIds = (ids: string[]): string[] =>
		modelIds(
			ids.map((id) => {
				if (available.has(id)) return id;
				const matches = managedModels.filter((model) => model.catalogModelId === id);
				return matches.length === 1 ? matches[0].id : '';
			})
		);
	const resolvedPreferred = resolveIds(preferredIds);
	if (resolvedPreferred.length > 0) return resolvedPreferred;

	const resolvedDefaults = resolveIds(defaultIds);
	if (resolvedDefaults.length > 0) return resolvedDefaults;

	return [availableIds[0] ?? ''];
};
