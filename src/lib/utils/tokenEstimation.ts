import { compactTokenCount } from '../../../wangh/dsh/packages/client/ui-primitives/src/client/token-count';

export function getAttachmentContentType(file: any): string {
	return (
		file?.content_type ??
		file?.file?.meta?.content_type ??
		file?.file?.content_type ??
		file?.meta?.content_type ??
		''
	);
}

export function isImageAttachment(file: any): boolean {
	return file?.type === 'image' || getAttachmentContentType(file).startsWith('image/');
}

export function formatTokenCount(tokens: unknown): string {
	const value = Number(tokens ?? 0);
	if (!Number.isFinite(value)) return '—';
	return compactTokenCount(Math.max(0, value), (unit, count) =>
		`${count}${unit === 'thousand' ? 'K' : 'M'}`
	);
}
