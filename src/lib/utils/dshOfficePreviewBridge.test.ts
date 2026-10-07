import { webcrypto } from 'node:crypto';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { createDshOfficePreviewBridge } from './dshOfficePreviewBridge';
import { convertDocxPreview } from './docxPreview';
import { pptxToImages } from './pptxToHtml';
import { DSH_DOCX_PREVIEW_REQUEST_MESSAGE, DSH_PPTX_PREVIEW_REQUEST_MESSAGE } from './dshSurface';

vi.mock('./docxPreview', () => ({ convertDocxPreview: vi.fn() }));
vi.mock('./pptxToHtml', () => ({ pptxToImages: vi.fn() }));

const origin = 'https://example.test';
const binding = { sessionId: 'session-a', workspaceRoot: '/workspace' };
const preview = () => ({
	html: '<p>Preview</p>',
	images: [{ mediaType: 'image/png', buffer: new Uint8Array([1, 2, 3]).buffer }]
});

function fixture() {
	const post = vi.fn();
	const target = { postMessage: post } as unknown as Window;
	const bridge = createDshOfficePreviewBridge();
	const event = (requestId: string, format: 'docx' | 'pptx' = 'docx', version = 1) => ({
		origin,
		source: target,
		data: {
			type: format === 'docx' ? DSH_DOCX_PREVIEW_REQUEST_MESSAGE : DSH_PPTX_PREVIEW_REQUEST_MESSAGE,
			requestId,
			...binding,
			path: `/workspace/example.${format}`,
			buffer: new Uint8Array([version]).buffer
		}
	});
	return { bridge, target, post, event };
}

beforeEach(() => {
	vi.stubGlobal('crypto', webcrypto);
	vi.mocked(convertDocxPreview)
		.mockReset()
		.mockImplementation(async () => preview());
	vi.mocked(pptxToImages)
		.mockReset()
		.mockResolvedValue({ images: ['data:image/png;base64,AA=='], width: 100, height: 100 });
});
afterEach(() => {
	vi.unstubAllGlobals();
});

it('rejects messages outside the active frame, origin, session, and workspace', async () => {
	const { bridge, target, post, event } = fixture();
	const valid = event('a');
	for (const invalid of [
		{ ...valid, origin: 'https://other.test' },
		{ ...valid, source: {} as Window },
		{ ...valid, data: { ...valid.data, sessionId: 'other-session' } },
		{ ...valid, data: { ...valid.data, workspaceRoot: '/other' } },
		{ ...valid, data: { ...valid.data, path: '/workspace/../private/example.docx' } }
	]) {
		expect(await bridge.handle(invalid, origin, target, binding)).toBe(false);
	}
	expect(await bridge.handle(valid, origin, target, { ...binding, sessionId: null })).toBe(false);
	expect(convertDocxPreview).not.toHaveBeenCalled();
	expect(post).not.toHaveBeenCalled();
});

it('shares identical conversions and retains image bytes for reopening the file', async () => {
	const { bridge, target, post, event } = fixture();
	await Promise.all([
		bridge.handle(event('a'), origin, target, binding),
		bridge.handle(event('b'), origin, target, binding)
	]);
	await bridge.handle(event('c'), origin, target, binding);
	expect(convertDocxPreview).toHaveBeenCalledTimes(1);
	expect(post).toHaveBeenCalledTimes(3);
	for (const [result, destination, transfer] of post.mock.calls) {
		expect(result.ok).toBe(true);
		expect(result.images[0].buffer.byteLength).toBe(3);
		expect(destination).toBe(origin);
		expect(transfer).toBeUndefined();
	}
	await bridge.handle(event('changed', 'docx', 2), origin, target, binding);
	expect(convertDocxPreview).toHaveBeenCalledTimes(2);
});

it('bounds concurrent conversions across both Office formats and deduplicates RPCs', async () => {
	const { bridge, target, post, event } = fixture();
	let finishDocx!: (value: ReturnType<typeof preview>) => void;
	let finishPptx!: (value: Awaited<ReturnType<typeof pptxToImages>>) => void;
	vi.mocked(convertDocxPreview).mockImplementationOnce(
		() =>
			new Promise((resolve) => {
				finishDocx = resolve;
			})
	);
	vi.mocked(pptxToImages).mockImplementationOnce(
		() =>
			new Promise((resolve) => {
				finishPptx = resolve;
			})
	);
	const first = bridge.handle(event('a'), origin, target, binding);
	const second = bridge.handle(event('b', 'pptx'), origin, target, binding);
	await bridge.handle(event('a'), origin, target, binding);
	await bridge.handle(event('c'), origin, target, binding);
	expect(post).toHaveBeenCalledTimes(1);
	expect(post.mock.calls[0][0]).toMatchObject({ requestId: 'c', ok: false, code: 'busy' });
	await vi.waitFor(() => {
		expect(convertDocxPreview).toHaveBeenCalledTimes(1);
		expect(pptxToImages).toHaveBeenCalledTimes(1);
	});
	finishDocx(preview());
	finishPptx({ images: ['data:image/png;base64,AA=='], width: 100, height: 100 });
	await Promise.all([first, second]);
	expect(post).toHaveBeenCalledTimes(3);
});

it('discards navigation-stale replies without releasing a new request with the same ID', async () => {
	const { bridge, target, post, event } = fixture();
	let finishOld!: (value: ReturnType<typeof preview>) => void;
	let finishNew!: (value: ReturnType<typeof preview>) => void;
	vi.mocked(convertDocxPreview)
		.mockImplementationOnce(
			() =>
				new Promise((resolve) => {
					finishOld = resolve;
				})
		)
		.mockImplementationOnce(
			() =>
				new Promise((resolve) => {
					finishNew = resolve;
				})
		);
	const old = bridge.handle(event('reused'), origin, target, binding);
	await vi.waitFor(() => expect(convertDocxPreview).toHaveBeenCalledTimes(1));
	bridge.clear();
	const current = bridge.handle(event('reused'), origin, target, binding);
	await vi.waitFor(() => expect(convertDocxPreview).toHaveBeenCalledTimes(2));
	finishOld(preview());
	await old;
	expect(post).not.toHaveBeenCalled();
	await bridge.handle(event('reused'), origin, target, binding);
	finishNew(preview());
	await current;
	expect(convertDocxPreview).toHaveBeenCalledTimes(2);
	expect(post).toHaveBeenCalledTimes(1);
	bridge.clear();
	await bridge.handle(event('after-clear'), origin, target, binding);
	expect(convertDocxPreview).toHaveBeenCalledTimes(3);
});

it('reports conversion failures and permits retry through the same bridge', async () => {
	const { bridge, target, post, event } = fixture();
	vi.mocked(convertDocxPreview).mockRejectedValueOnce(new Error('Invalid file'));
	await bridge.handle(event('a'), origin, target, binding);
	expect(post.mock.calls[0][0]).toMatchObject({ ok: false, code: 'render-failed' });
	await bridge.handle(event('a'), origin, target, binding);
	expect(post.mock.calls[1][0]).toMatchObject({ ok: true });
	expect(convertDocxPreview).toHaveBeenCalledTimes(2);
});

it('keeps separate chat and inspection frames isolated while reusing the implementation', async () => {
	const first = fixture();
	const second = fixture();
	await first.bridge.handle(first.event('a'), origin, first.target, binding);
	expect(await second.bridge.handle(first.event('b'), origin, second.target, binding)).toBe(false);
	await second.bridge.handle(second.event('a'), origin, second.target, binding);
	expect(convertDocxPreview).toHaveBeenCalledTimes(2);
	expect(first.post).toHaveBeenCalledTimes(1);
	expect(second.post).toHaveBeenCalledTimes(1);
});

it('reuses local attachment previews across modal reopenings and clears them on navigation', async () => {
	const { bridge } = fixture();
	const scope = ['account-a', 'session-a', 'attachment.docx'];
	const buffer = new Uint8Array([1, 2, 3]).buffer;
	const first = await bridge.readDocx(scope, buffer);
	const reopened = await bridge.readDocx(scope, buffer.slice(0));
	expect(reopened).toBe(first);
	expect(reopened.images[0].buffer.byteLength).toBe(3);
	expect(convertDocxPreview).toHaveBeenCalledTimes(1);
	await bridge.readDocx(['account-b', 'session-a', 'attachment.docx'], buffer);
	expect(convertDocxPreview).toHaveBeenCalledTimes(2);
	await bridge.readDocx(scope, new Uint8Array([4]).buffer);
	expect(convertDocxPreview).toHaveBeenCalledTimes(3);
	await bridge.readPptx(scope, buffer);
	await bridge.readPptx(scope, buffer.slice(0));
	expect(pptxToImages).toHaveBeenCalledTimes(1);
	bridge.clear();
	await bridge.readDocx(scope, buffer);
	await bridge.readPptx(scope, buffer);
	expect(convertDocxPreview).toHaveBeenCalledTimes(4);
	expect(pptxToImages).toHaveBeenCalledTimes(2);
});

it('shares one conversion cache between the file modal and the existing frame bridge', async () => {
	const { bridge, target, post, event } = fixture();
	const request = event('modal-shared');
	const { sessionId, workspaceRoot, path, buffer } = request.data;
	await bridge.readDocx([sessionId, workspaceRoot, path, ''], buffer);
	await bridge.handle(request, origin, target, binding);
	expect(convertDocxPreview).toHaveBeenCalledTimes(1);
	expect(post.mock.calls[0][0]).toMatchObject({ ok: true, html: '<p>Preview</p>' });
});
