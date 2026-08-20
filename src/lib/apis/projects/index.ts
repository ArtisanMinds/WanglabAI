import { WEBUI_API_BASE_URL } from '$lib/constants';

export type WanglabProject = {
	id: number;
	user_id: string;
	name: string;
	slug: string;
	description?: string | null;
	type: string;
	root_path?: string | null;
	default_profile?: string | null;
	terminal_context_id?: string | null;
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
	type?: string;
	root_path?: string;
	default_profile?: string;
	terminal_context_id?: string;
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

const request = async <T>(token: string, path = '', options: RequestInit = {}): Promise<T> => {
	const response = await fetch(`${PROJECTS_API}${path}`, {
		...options,
		headers: {
			Accept: 'application/json',
			Authorization: `Bearer ${token}`,
			...(options.body === undefined ? {} : { 'Content-Type': 'application/json' }),
			...(options.headers ?? {})
		}
	});
	if (!response.ok) throw new Error(await readError(response));
	if (response.status === 204) return undefined as T;
	return (await response.json()) as T;
};

export const listWanglabProjects = async (token: string, signal?: AbortSignal) =>
	request<{ items: WanglabProject[]; total: number }>(token, '', { signal });

export const getWanglabProject = async (token: string, id: number, signal?: AbortSignal) =>
	request<WanglabProject>(token, `/${encodeURIComponent(id)}`, { signal });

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
