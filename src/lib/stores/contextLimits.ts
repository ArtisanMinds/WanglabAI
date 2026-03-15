/**
 * Model context limits — fetched from backend /api/v1/utils/context-limits/{model_id}.
 * Single source of truth lives in backend context_limits.py.
 * Results are cached per model_id for the session lifetime.
 */

import { WEBUI_API_BASE_URL } from '$lib/constants';

type ContextLimits = { max: number; recommended: number };

const DEFAULT_LIMITS: ContextLimits = { max: 128_000, recommended: 64_000 };
const cache = new Map<string, ContextLimits>();
const pending = new Map<string, Promise<ContextLimits>>();

/**
 * Synchronous getter — returns cached value or default.
 * Call fetchContextLimits() first to populate the cache.
 */
export function getContextLimits(modelId: string): ContextLimits {
	if (!modelId) return DEFAULT_LIMITS;
	return cache.get(modelId) ?? DEFAULT_LIMITS;
}

/**
 * Async fetch from backend. Caches the result so subsequent
 * getContextLimits() calls return the real values.
 */
export async function fetchContextLimits(
	token: string,
	modelId: string
): Promise<ContextLimits> {
	if (!modelId) return DEFAULT_LIMITS;
	const cached = cache.get(modelId);
	if (cached) return cached;
	const inflight = pending.get(modelId);
	if (inflight) return inflight;

	const request = (async () => {
		try {
			const res = await fetch(
				`${WEBUI_API_BASE_URL}/utils/context-limits/${encodeURIComponent(modelId)}`,
				{ headers: { authorization: `Bearer ${token}` } }
			);
			if (res.ok) {
				const data = await res.json();
				const limits: ContextLimits = {
					max: data.max_context ?? DEFAULT_LIMITS.max,
					recommended: data.recommended_context ?? DEFAULT_LIMITS.recommended
				};
				cache.set(modelId, limits);
				return limits;
			}
		} catch (e) {
			console.warn('Failed to fetch context limits for', modelId, e);
		}
		return DEFAULT_LIMITS;
	})();

	pending.set(modelId, request);
	return request.finally(() => {
		pending.delete(modelId);
	});
}
