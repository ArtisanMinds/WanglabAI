import { OfficePreviewCache } from './officePreviewCache';
import {
	DSH_DOCX_PREVIEW_RESULT_MESSAGE,
	DSH_PPTX_PREVIEW_RESULT_MESSAGE,
	dshDocxPreviewRequest,
	dshPptxPreviewRequest,
	renderDshDocxPreview,
	renderDshPptxPreview,
	type DshDocxPreviewContent,
	type DshDocxPreviewResult,
	type DshPptxPreviewResult
} from './dshSurface';

/** One frame owns validation, bounded conversions, and cache invalidation for both chat views. */
export function createDshOfficePreviewBridge() {
	let generation = 0;
	const pending = new Map<string, number>();
	const docxCache = new OfficePreviewCache<DshDocxPreviewContent>(
		(value) =>
			value.html.length * 2 + value.images.reduce((sum, image) => sum + image.buffer.byteLength, 0)
	);
	const pptxCache = new OfficePreviewCache<{ images: string[]; width: number; height: number }>(
		(value) => value.images.reduce((sum, image) => sum + image.length * 2, 0)
	);
	const readDocx = (scope: readonly string[], buffer: ArrayBuffer) =>
		docxCache.read(scope, buffer, async (source) => {
			const { convertDocxPreview } = await import('./docxPreview');
			return convertDocxPreview(source);
		});
	const readPptx = (scope: readonly string[], buffer: ArrayBuffer) =>
		pptxCache.read(scope, buffer, async (source) => {
			const { pptxToImages } = await import('./pptxToHtml');
			return pptxToImages(source);
		});

	return {
		/** Local attachment modals reuse the frame's cache after closing and reopening. */
		readDocx,
		readPptx,
		async handle(
			event: Pick<MessageEvent, 'origin' | 'source' | 'data'>,
			origin: string,
			target: Window | null,
			binding: { sessionId: string | null; workspaceRoot: string | null }
		): Promise<boolean> {
			if (target === null || binding.sessionId === null || binding.workspaceRoot === null)
				return false;
			const expected = { sessionId: binding.sessionId, workspaceRoot: binding.workspaceRoot };
			const docx = dshDocxPreviewRequest(event, origin, target, expected);
			const pptx = docx ? null : dshPptxPreviewRequest(event, origin, target, expected);
			const request = docx ?? pptx;
			if (request === null) return false;
			if (pending.has(request.requestId)) return true;
			const requestGeneration = generation;
			const respond = (result: DshDocxPreviewResult | DshPptxPreviewResult) => {
				// Structured cloning preserves cached image buffers for subsequent previews.
				if (requestGeneration === generation) target.postMessage(result, origin);
			};
			if (pending.size >= 2) {
				respond({
					type: docx ? DSH_DOCX_PREVIEW_RESULT_MESSAGE : DSH_PPTX_PREVIEW_RESULT_MESSAGE,
					requestId: request.requestId,
					sessionId: request.sessionId,
					path: request.path,
					ok: false,
					code: 'busy'
				});
				return true;
			}
			pending.set(request.requestId, requestGeneration);
			const scope = [
				request.sessionId,
				request.workspaceRoot,
				request.path,
				request.attachmentId ?? ''
			];
			try {
				const result = docx
					? await renderDshDocxPreview(docx, (buffer) => readDocx(scope, buffer))
					: await renderDshPptxPreview(pptx!, (buffer) => readPptx(scope, buffer));
				respond(result);
			} finally {
				if (pending.get(request.requestId) === requestGeneration) pending.delete(request.requestId);
			}
			return true;
		},
		/** Navigation and teardown retire pending replies and all session-scoped cache entries. */
		clear(): void {
			generation += 1;
			pending.clear();
			docxCache.clear();
			pptxCache.clear();
		}
	};
}
