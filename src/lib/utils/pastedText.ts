import { PASTED_TEXT_CHARACTER_LIMIT } from '$lib/constants';

export function normalizePastedTextLimit(value: unknown): number {
	return typeof value === 'number' && Number.isFinite(value)
		? Math.min(1_000_000, Math.max(1, Math.trunc(value)))
		: PASTED_TEXT_CHARACTER_LIMIT;
}
