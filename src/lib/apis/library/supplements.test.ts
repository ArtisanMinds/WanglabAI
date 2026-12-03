import { afterEach, describe, expect, it, vi } from 'vitest';
import { supplementUrl, uploadSupplement } from './index';

afterEach(() => { vi.unstubAllGlobals(); });

class FakeRequest {
	static last: FakeRequest;
	headers: Record<string, string> = {};
	upload: { onprogress?: (event: { lengthComputable: boolean; loaded: number; total: number }) => void } = {};
	method = ''; url = ''; body: unknown; status = 0; response: unknown; responseType = '';
	onload?: () => void; onerror?: () => void; onabort?: () => void;
	constructor() { FakeRequest.last = this; }
	open(method: string, url: string) { this.method = method; this.url = url; }
	setRequestHeader(name: string, value: string) { this.headers[name] = value; }
	send(body: unknown) { this.body = body; }
	abort() { this.onabort?.(); }
}

describe('Library supplementary materials', () => {
	it('streams the file as the request body and reports progress', async () => {
		vi.stubGlobal('XMLHttpRequest', FakeRequest);
		const file = new File(['synthetic video'], 'trial 1.mp4', { type: 'video/mp4' });
		const progress = vi.fn();
		const pending = uploadSupplement('token', { shareId: 'share/a' }, file, progress);
		const request = FakeRequest.last;
		expect(request.method).toBe('POST');
		expect(request.url).toMatch(/\/groups\/shares\/share%2Fa\/supplements\?name=trial\+1\.mp4$/);
		expect(request.headers).toMatchObject({ Authorization: 'Bearer token', 'X-File-Size': String(file.size) });
		expect(request.body).toBe(file);
		request.upload.onprogress?.({ lengthComputable: true, loaded: 5, total: 10 });
		expect(progress).toHaveBeenCalledWith(0.5);
		request.status = 200; request.response = { id: 'supplement' };
		request.onload?.();
		await expect(pending).resolves.toEqual({ id: 'supplement' });
	});

	it('shows structured upload errors without losing the response code', async () => {
  vi.stubGlobal('XMLHttpRequest', FakeRequest);
  const pending = uploadSupplement('token', { paperId: 'paper' }, new File(['x'], 'data.csv'));
  const detail = { code: 'group_funding_required', message: 'Contact the group PI.' };
  FakeRequest.last.status = 402; FakeRequest.last.response = { detail };
  FakeRequest.last.onload?.();
  await expect(pending).rejects.toMatchObject({ message: detail.message, status: 402, code: detail.code, detail });
 });

	it('surfaces server details and cancellation', async () => {
		vi.stubGlobal('XMLHttpRequest', FakeRequest);
		const file = new File(['x'], 'data.csv');
		const failed = uploadSupplement('token', { paperId: 'paper' }, file);
		FakeRequest.last.status = 413; FakeRequest.last.response = { detail: 'Supplementary materials are limited to 1 GB per file' };
		FakeRequest.last.onload?.();
		await expect(failed).rejects.toMatchObject({ message: 'Supplementary materials are limited to 1 GB per file', status: 413 });
		const controller = new AbortController();
		const cancelled = uploadSupplement('token', { paperId: 'paper' }, file, undefined, controller.signal);
		controller.abort();
		await expect(cancelled).rejects.toMatchObject({ name: 'AbortError' });
		expect(supplementUrl({ paperId: 'paper' }, 'file', true)).toMatch(/\/papers\/paper\/supplements\/file\/content\?download=true$/);
	});
});
