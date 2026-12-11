import { WEBUI_BASE_URL, WEBUI_BUILD_HASH } from '$lib/constants';
import { toast } from 'svelte-sonner';

type UnknownError = {
	code?: number;
	trace?: string;
	next?: string;
	detail?: string;
	error_message?: string;
	message?: string;
};

// Model availability changes only when an administrator refreshes the catalog.
// Keep the resident snapshot warm across new-chat/model-picker transitions;
// callers that know a catalog write happened still use refresh=true.
const MODEL_CATALOG_CACHE_TTL_MS = 30_000;
const modelCatalogRequests = new Map<string, Promise<any[]>>();
const modelCatalogCache = new Map<string, { expiresAt: number; data: any[] }>();

/** Clear the short-lived browser model snapshot after an administrator update. */
export const invalidateModelsCache = () => {
	modelCatalogCache.clear();
};

export const handleError = (e: UnknownError | string) => {
	console.error(e);
	if (typeof e === 'object') {
		const errorMsg = e?.detail || e?.error_message || e?.message || JSON.stringify(e);
		toast.error(errorMsg);
		if (e?.code && e?.code >= 400 && e?.next) {
			window.location.reload();
		}
	} else {
		toast.error(e);
	}
	throw e;
};

export const getModels = (
	token: string = '',
	base: boolean = false,
	refresh: boolean = false
): Promise<any[]> => {
	const cacheKey = `${base ? 'base' : 'models'}\u0000${token}`;
	if (!refresh) {
		const cached = modelCatalogCache.get(cacheKey);
		if (cached && cached.expiresAt > Date.now()) return Promise.resolve(cached.data);
		const pending = modelCatalogRequests.get(cacheKey);
		if (pending) return pending;
	} else {
		modelCatalogCache.delete(cacheKey);
	}

	const searchParams = new URLSearchParams();
	if (refresh) {
		searchParams.append('refresh', 'true');
	}

	const request = fetch(
		`${WEBUI_BASE_URL}/api/models${base ? '/base' : ''}?${searchParams.toString()}`,
		{
			method: 'GET',
			cache: 'no-store',
			signal: AbortSignal.timeout(15_000),
			headers: {
				Accept: 'application/json',
				'Content-Type': 'application/json',
				...(token && { authorization: `Bearer ${token}` })
			}
		}
	)
		.then(async (response) => {
			if (!response.ok) throw { ...(await response.json()), status: response.status };
			const payload = await response.json();
			const data = payload?.data ?? [];
			modelCatalogCache.set(cacheKey, {
				expiresAt: Date.now() + MODEL_CATALOG_CACHE_TTL_MS,
				data
			});
			return data;
		})
		.catch((error) => {
			console.error(error);
			throw error;
		})
		.finally(() => {
			if (modelCatalogRequests.get(cacheKey) === request) modelCatalogRequests.delete(cacheKey);
		});

	modelCatalogRequests.set(cacheKey, request);
	return request;
};

export const getUsage = async (token: string = '') => {
	let error = null;

	const res = await fetch(`${WEBUI_BASE_URL}/api/usage`, {
		method: 'GET',
		headers: {
			'Content-Type': 'application/json',
			...(token && { Authorization: `Bearer ${token}` })
		}
	})
		.then(async (res) => {
			if (!res.ok) throw await res.json();
			return res.json();
		})
		.catch((err) => {
			console.error(err);
			error = err;
			return null;
		});

	if (error) {
		throw error;
	}

	return res;
};

export const getBackendConfig = async () => {
	let error = null;

	const res = await fetch(`${WEBUI_BASE_URL}/api/config`, {
		method: 'GET',
		credentials: 'include',
		headers: {
			'Content-Type': 'application/json'
		}
	})
		.then(async (res) => {
			if (!res.ok) throw await res.json();
			return res.json();
		})
		.catch((err) => {
			console.error(err);
			error = err;
			return null;
		});

	if (error) {
		throw error;
	}

	return res;
};

export const getChangelog = async () => {
	let error = null;

	const res = await fetch(`${WEBUI_BASE_URL}/api/changelog`, {
		method: 'GET',
		headers: {
			'Content-Type': 'application/json'
		}
	})
		.then(async (res) => {
			if (!res.ok) throw await res.json();
			return res.json();
		})
		.catch((err) => {
			console.error(err);
			error = err;
			return null;
		});

	if (error) {
		throw error;
	}

	return res;
};

export const getVersion = async (token: string) => {
	let error = null;

	const res = await fetch(`${WEBUI_BASE_URL}/api/version`, {
		method: 'GET',
		cache: 'no-store',
		signal: AbortSignal.timeout(5000),
		headers: {
			'Content-Type': 'application/json',
			'X-Wanglab-Client-Build': WEBUI_BUILD_HASH,
			Authorization: `Bearer ${token}`
		}
	})
		.then(async (res) => {
			if (!res.ok) throw await res.json();
			return res.json();
		})
		.catch((err) => {
			console.error(err);
			error = err;
			return null;
		});

	if (error) {
		throw error;
	}

	return res;
};

export const getWebhookUrl = async (token: string) => {
	let error = null;

	const res = await fetch(`${WEBUI_BASE_URL}/api/webhook`, {
		method: 'GET',
		headers: {
			'Content-Type': 'application/json',
			Authorization: `Bearer ${token}`
		}
	})
		.then(async (res) => {
			if (!res.ok) throw await res.json();
			return res.json();
		})
		.catch((err) => {
			console.error(err);
			error = err;
			return null;
		});

	if (error) {
		throw error;
	}

	return res.url;
};

export const updateWebhookUrl = async (token: string, url: string) => {
	let error = null;

	const res = await fetch(`${WEBUI_BASE_URL}/api/webhook`, {
		method: 'POST',
		headers: {
			'Content-Type': 'application/json',
			Authorization: `Bearer ${token}`
		},
		body: JSON.stringify({
			url: url
		})
	})
		.then(async (res) => {
			if (!res.ok) throw await res.json();
			return res.json();
		})
		.catch((err) => {
			console.error(err);
			error = err;
			return null;
		});

	if (error) {
		throw error;
	}

	return res.url;
};

export interface ModelConfig {
	id: string;
	name: string;
	meta: ModelMeta;
	base_model_id?: string;
	params: ModelParams;
}

export interface ModelMeta {
	description?: string;
	capabilities?: {
		citations?: boolean;
		file_upload?: boolean;
		is_image_model?: boolean;
		status_updates?: boolean;
		vision?: boolean;
		[key: string]: unknown;
	};
	tags?: { name: string }[];
	user?: { community?: boolean; username?: string; name?: string };
	profile_image_url?: string;
	hidden?: boolean;
}

export interface ModelParams {}

export type GlobalModelConfig = ModelConfig[];
