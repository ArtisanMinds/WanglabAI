import { WEBUI_API_BASE_URL } from '$lib/constants';

export type MemoryItem = {
	id: string;
	kind: 'auto' | 'manual' | string;
	content: string;
	outcome?: string | null;
	source_chat_id?: string | null;
	source_chat_title?: string | null;
	source_question?: string | null;
	rating: -1 | 0 | 1 | number;
	recall_count: number;
	last_recalled_at?: number | null;
	last_recalled_chat_id?: string | null;
	created_at: number;
	updated_at: number;
};

export type MemorySettings = {
	available: boolean;
	enabled: boolean;
	count: number;
	pending: number;
};

export type MemoryConfig = {
	ENABLE_USER_MEMORY: boolean;
	USER_MEMORY_MODEL: string;
	USER_MEMORY_RECALL_TOP_K: number;
	USER_MEMORY_RECALL_TOKEN_BUDGET: number;
};

const request = async <T>(token: string, path: string, init: RequestInit = {}): Promise<T> => {
	const res = await fetch(`${WEBUI_API_BASE_URL}/memories${path}`, {
		...init,
		headers: {
			Accept: 'application/json',
			...(init.body ? { 'Content-Type': 'application/json' } : {}),
			authorization: `Bearer ${token}`
		}
	});
	if (!res.ok) {
		const error = await res.json().catch(() => ({}));
		throw error?.detail ?? `${res.status}`;
	}
	return res.json();
};

export const getMemorySettings = (token: string) => request<MemorySettings>(token, '/settings');

export const setMemoryEnabled = (token: string, enabled: boolean) =>
	request<MemorySettings>(token, '/settings', {
		method: 'POST',
		body: JSON.stringify({ enabled })
	});

export const getMemories = (token: string) => request<MemoryItem[]>(token, '/');

export const addMemory = (token: string, content: string) =>
	request<MemoryItem>(token, '/add', { method: 'POST', body: JSON.stringify({ content }) });

export const updateMemory = (token: string, id: string, content: string) =>
	request<MemoryItem>(token, `/${encodeURIComponent(id)}/update`, {
		method: 'POST',
		body: JSON.stringify({ content })
	});

export const rateMemory = (token: string, id: string, rating: -1 | 0 | 1) =>
	request<MemoryItem>(token, `/${encodeURIComponent(id)}/rate`, {
		method: 'POST',
		body: JSON.stringify({ rating })
	});

export const deleteMemory = (token: string, id: string) =>
	request<{ status: boolean }>(token, `/${encodeURIComponent(id)}`, { method: 'DELETE' });

export const clearMemories = (token: string) =>
	request<{ status: boolean; deleted: number }>(token, '/', { method: 'DELETE' });

export const getMemoryConfig = (token: string) => request<MemoryConfig>(token, '/config');

export const updateMemoryConfig = (token: string, config: MemoryConfig) =>
	request<MemoryConfig>(token, '/config', { method: 'POST', body: JSON.stringify(config) });
