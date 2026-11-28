import { WEBUI_API_BASE_URL } from '$lib/constants';
import { uploadFormData, type UploadOptions } from '$lib/apis/files';

export type WanglabProject = {
	id: number;
	user_id: string;
	name: string;
	slug: string;
	description?: string | null;
	quota_bytes: number;
	meta: Record<string, unknown>;
	archived: boolean;
	created_at: number;
	updated_at: number;
	deleted_at?: number | null;
};

export type WanglabProjectForm = {
	name: string;
	description?: string;
	quota_bytes?: number;
	meta?: Record<string, unknown>;
};

export type WanglabProjectUpdate = Partial<WanglabProjectForm> & { archived?: boolean };

export type WanglabProjectChat = {
	id: string;
	user_id: string;
	title: string;
	chat: Record<string, unknown>;
	updated_at: number;
	created_at: number;
	archived: boolean;
	pinned?: boolean;
	meta?: Record<string, unknown>;
	folder_id?: string | null;
	project_id?: number | null;
};

const PROJECTS_API = `${WEBUI_API_BASE_URL}/wanglab/agents/projects`;

const readError = async (response: Response): Promise<string> => {
	const body = await response.text().catch(() => '');
	if (!body) return response.statusText || `Request failed (${response.status})`;
	try {
		const payload = JSON.parse(body) as { detail?: unknown; message?: unknown };
		if (typeof payload.detail === 'string') return payload.detail;
		if (typeof payload.message === 'string') return payload.message;
	} catch {
		// Keep plain-text errors useful to callers.
	}
	return body;
};

const request = async <T>(
	token: string,
	path = '',
	options: RequestInit = {},
	base = PROJECTS_API,
	onResponse?: (response: Response) => void
): Promise<T> => {
	const response = await fetch(`${base}${path}`, {
		...options,
		headers: {
			Accept: 'application/json',
			Authorization: `Bearer ${token}`,
			...(options.body === undefined || options.body instanceof FormData
				? {}
				: { 'Content-Type': 'application/json' }),
			...(options.headers ?? {})
		}
	});
	if (!response.ok) throw new Error(await readError(response));
	if (response.status === 204) return undefined as T;
	const result = (await response.json()) as T;
	onResponse?.(response);
	return result;
};

export const listWanglabProjects = async (token: string, signal?: AbortSignal) =>
	request<{ items: WanglabProject[]; total: number }>(token, '', { signal });

export const listWanglabProjectChats = async (
	token: string,
	id: number,
	options: { includeArchived?: boolean; limit?: number; signal?: AbortSignal } = {}
) => {
	const search = new URLSearchParams({
		include_archived: String(options.includeArchived ?? false),
		limit: String(options.limit ?? 100)
	});
	return request<WanglabProjectChat[]>(
		token,
		`/${encodeURIComponent(id)}/chats?${search.toString()}`,
		{ signal: options.signal }
	);
};

export const createWanglabProject = async (
	token: string,
	form: WanglabProjectForm,
	signal?: AbortSignal
) =>
	request<WanglabProject>(token, '', {
		method: 'POST',
		body: JSON.stringify(form),
		signal
	});

export const updateWanglabProject = async (
	token: string,
	id: number,
	form: WanglabProjectUpdate,
	signal?: AbortSignal
) =>
	request<WanglabProject>(token, `/${encodeURIComponent(id)}`, {
		method: 'PUT',
		body: JSON.stringify(form),
		signal
	});

export const deleteWanglabProject = async (token: string, id: number, signal?: AbortSignal) =>
	request<boolean>(token, `/${encodeURIComponent(id)}`, { method: 'DELETE', signal });

export type WorkspaceScope = {
	projectId: number | null;
	chatId?: string | null;
	folderId?: string | null;
};
export type WorkspaceDirectory = { key: string; name: string; path?: string; scope: WorkspaceScope };
export type WorkspaceFile = {
	path: string;
	name: string;
	type: string;
	size: number | null;
	modified?: number | string;
	created?: number | string;
	content_available?: boolean | null;
	text_available?: boolean;
	stored_size?: number;
	content_type?: string;
	file_id?: string;
	source_file_id?: string;
	chat_id?: string | null;
	folder_id?: string;
	project_id?: number;
	source_chat_id?: string;
	workspace_name?: string;
	read_only?: boolean;
};
export type WorkspaceTrashEntry = WorkspaceFile & { trash_id: string; deleted_at: number };
export type WorkspaceStorage = {
	used_bytes: number;
	active_bytes: number;
	deleted_bytes: number;
	quota_bytes: number;
	quota_used_bytes: number;
	object_count: number;
	metered: boolean;
	trash: WorkspaceTrashEntry[];
};
export type WorkspaceQuota = {
	quota_bytes: number;
	quota_used_bytes: number;
	available_bytes: number | null;
};
export type WorkspaceOverview = WorkspaceQuota & {
	available_bytes: number;
	personal_bytes: number;
	personal_deleted_bytes: number;
	personal_files: {
		record_count: number;
		available_count: number;
		cached_count: number;
		cached_bytes: number;
		text_only_count: number;
		missing_count: number;
		missing_bytes: number;
		stored_bytes: number;
	};
	workspaces: { key: string; name?: string; used_bytes: number; deleted_bytes: number; object_count: number; directories?: Record<string, number> }[];
};

const WORKSPACE_API = `${WEBUI_API_BASE_URL}/wanglab/agents/workspace`;
const workspacePath = (action: string, scope: WorkspaceScope, path?: string) => {
	const query = new URLSearchParams();
	if (scope.projectId !== null) query.set('project_id', String(scope.projectId));
	if (scope.chatId) query.set('chat_id', scope.chatId);
	if (scope.folderId) query.set('folder_id', scope.folderId);
	if (path !== undefined) query.set('path', path);
	return `/${action}?${query}`;
};

export type WorkspacePreparation = { root: string; supported: boolean };
let preparationToken = '';
const folderPreparations = new Map<string, Promise<WorkspacePreparation>>();

export const invalidateWorkspacePreparation = (folderId?: string) => {
	if (folderId) folderPreparations.delete(folderId);
	else folderPreparations.clear();
};

export const prepareWorkspaceFolder = (
	token: string,
	scope: WorkspaceScope
): Promise<WorkspacePreparation | null> => {
	if (!scope.folderId) return Promise.resolve(null);
	if (preparationToken !== token) {
		preparationToken = token;
		folderPreparations.clear();
	}
	const folderId = scope.folderId;
	const cached = folderPreparations.get(folderId);
	if (cached) return cached;
	// A directory navigation can stop waiting, but cannot cancel a preparation
	// shared with another view or a folder chooser.
	const preparation = request<WorkspacePreparation>(
		token,
		workspacePath('prepare', { projectId: null, folderId }),
		{ method: 'POST' },
		WORKSPACE_API
	).then((value) => {
		if (!value.supported || typeof value.root !== 'string')
			throw new Error('Folder files are temporarily unavailable. Please try again.');
		return value;
	}).catch((error) => {
		if (folderPreparations.get(folderId) === preparation) folderPreparations.delete(folderId);
		throw error;
	});
	folderPreparations.set(folderId, preparation);
	return preparation;
};

export const getWorkspaceFiles = async (
	token: string,
	scope: WorkspaceScope,
	path: string,
	signal?: AbortSignal,
	includeStorage = false
) => {
	signal?.throwIfAborted();
	await prepareWorkspaceFolder(token, scope);
	signal?.throwIfAborted();
	return request<{ entries: WorkspaceFile[]; storage?: WorkspaceStorage | null }>(
		token,
		`${workspacePath('list', scope, path)}&include_storage=${includeStorage}`,
		{ signal },
		WORKSPACE_API
	);
};

export const getWorkspaceStorage = (token: string, scope: WorkspaceScope, signal?: AbortSignal) =>
	request<WorkspaceStorage>(token, `${workspacePath('storage', scope)}&include_conversation_trash=true`, { signal }, WORKSPACE_API);

export const getPersonalFiles = (token: string, trash = false, signal?: AbortSignal, allWorkspaces = false) =>
	request<{ entries: WorkspaceFile[]; unavailable_directories?: number }>(
		token,
		`/files?trash=${trash}${allWorkspaces ? '&all_workspaces=true' : ''}`,
		{ signal },
		WORKSPACE_API
	);

export const getWorkspaceOverview = (token: string, signal?: AbortSignal) =>
	request<WorkspaceOverview>(token, '/overview', { signal }, WORKSPACE_API);

export type WorkspaceSourceChat = { id: string; title: string; created_at: number; updated_at: number };

export const getWorkspaceSourceChats = (
	token: string,
	scope: WorkspaceScope,
	path: string,
	fileId?: string,
	signal?: AbortSignal,
	onMetadata?: (value: { partial: boolean }) => void
) =>
	request<WorkspaceSourceChat[]>(
		token,
		`${workspacePath('source-chats', scope, path)}${fileId ? `&file_id=${encodeURIComponent(fileId)}` : ''}`,
		{ signal, cache: 'no-store' },
		WORKSPACE_API,
		(response) => onMetadata?.({ partial: response.headers.get('X-Search-Partial') === 'true' })
	);

export const workspaceDownloadUrl = (
	scope: WorkspaceScope,
	path: string,
	trashId?: string,
	archive = false,
	archiveName?: string,
	sourceChatId?: string
) =>
	`${WORKSPACE_API}${workspacePath('download', scope, path)}${trashId ? `&trash_id=${encodeURIComponent(trashId)}` : ''}${archive ? '&archive=true' : ''}${archiveName ? `&archive_name=${encodeURIComponent(archiveName)}` : ''}${sourceChatId ? `&source_chat_id=${encodeURIComponent(sourceChatId)}` : ''}`;

export const recycleWorkspaceEntry = (token: string, scope: WorkspaceScope, path: string) =>
	request(token, workspacePath('delete', scope, path), { method: 'DELETE' }, WORKSPACE_API);

export const restoreWorkspaceEntry = (token: string, scope: WorkspaceScope, trashId: string, sourceChatId?: string) =>
	request(
		token,
		workspacePath('restore', scope),
		{ method: 'POST', body: JSON.stringify({ trash_id: trashId, source_chat_id: sourceChatId }) },
		WORKSPACE_API
	);

export const emptyWorkspaceTrash = (token: string, scope: WorkspaceScope, trashIds?: string[], sourceChatId?: string) =>
	request(
		token,
		workspacePath('purge-deleted', scope),
		{
			method: 'POST',
			body: trashIds ? JSON.stringify({ trash_ids: trashIds, source_chat_id: sourceChatId }) : undefined
		},
		WORKSPACE_API
	);

const scopeBody = (scope: WorkspaceScope) => ({
	project_id: scope.projectId,
	folder_id: scope.folderId,
	chat_id: scope.chatId
});

export const createWorkspaceDirectory = (token: string, scope: WorkspaceScope, path: string) =>
	request(
		token,
		'/mkdir',
		{ method: 'POST', body: JSON.stringify({ ...scopeBody(scope), path }) },
		WORKSPACE_API
	);

export const writeWorkspaceFile = (
	token: string,
	scope: WorkspaceScope,
	path: string,
	content: string,
	signal?: AbortSignal
) =>
	request(
		token,
		'/write',
		{ method: 'POST', body: JSON.stringify({ ...scopeBody(scope), path, content }), signal },
		WORKSPACE_API
	);

export const renameWorkspaceEntry = (
	token: string,
	scope: WorkspaceScope,
	source: string,
	destination: string,
	destinationScope: WorkspaceScope = scope,
	fileId?: string
) =>
	request(
		token,
		'/move',
		{ method: 'POST', body: JSON.stringify({ ...scopeBody(scope), source, destination, destination_scope: scopeBody(destinationScope), file_id: fileId }) },
		WORKSPACE_API
	);

export const uploadWorkspaceFile = (
	token: string,
	scope: WorkspaceScope,
	directory: string,
	file: File,
	options?: UploadOptions & { relativePath?: string; createOnly?: boolean }
) => {
	const data = new FormData();
	data.append('file', file);
	const path = workspacePath(options?.createOnly ? 'create' : 'upload', scope) + `&directory=${encodeURIComponent(directory)}`;
	const relativePath = options?.relativePath;
	const uploadPath = relativePath === undefined
		? path
		: `${path}&relative_path=${encodeURIComponent(relativePath)}`;
	return uploadFormData<WorkspaceFile>(`${WORKSPACE_API}${uploadPath}`, token, data, options);
};
