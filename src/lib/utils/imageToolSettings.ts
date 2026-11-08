import type { ImageResolution } from '$lib/apis/agents';

const ORDER: ImageResolution[] = ['1K', '2K', '4K'];

/** Keep a resolution the model offers: the highest one not above `wanted`, else the lowest offered. */
export const clampImageResolution = (
	wanted: ImageResolution,
	supported: ImageResolution[]
): ImageResolution => {
	const offered = ORDER.filter((value) => supported.includes(value));
	const allowed = offered.filter((value) => ORDER.indexOf(value) <= ORDER.indexOf(wanted));
	return allowed.at(-1) ?? offered[0] ?? '1K';
};
