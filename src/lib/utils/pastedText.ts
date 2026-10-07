import { PASTED_TEXT_CHARACTER_LIMIT } from '$lib/constants';

export const PASTED_TEXT_LIMIT_OPTIONS = [512, 1024, 2048, 4096] as const;

export function normalizePastedTextLimit(value: unknown): number {
	if (typeof value !== 'number' || !Number.isFinite(value)) return PASTED_TEXT_CHARACTER_LIMIT;
	return PASTED_TEXT_LIMIT_OPTIONS.reduce<number>((nearest, option) =>
		Math.abs(option - value) < Math.abs(nearest - value) ? option : nearest,
		PASTED_TEXT_CHARACTER_LIMIT
	);
}
