import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { deleteFileById, uploadFile } from './index';
import { uploadWorkspaceFile } from '$lib/apis/projects';

class UploadRequest {
	static instances: UploadRequest[] = [];
	url = '';
	data: FormData | null = null;
	status = 200;
	statusText = '';
	responseText = '';
	headers = new Map<string, string>();
	upload = { onprogress: null as ((event: object) => void) | null };
	onload: (() => void) | null = null;
	onloadend: (() => void) | null = null;
	onabort: (() => void) | null = null;
	onerror: (() => void) | null = null;
	constructor() {
		UploadRequest.instances.push(this);
	}
	open(_method: string, url: string) {
		this.url = url;
	}
	setRequestHeader(name: string, value: string) {
		this.headers.set(name, value);
	}
	send(data: FormData) {
		this.data = data;
	}
	abort() {
		this.onabort?.();
		this.onloadend?.();
	}
	respond(body: object, status = 200) {
		this.status = status;
		this.responseText = JSON.stringify(body);
		this.onload?.();
		this.onloadend?.();
	}
}

beforeEach(() => {
	UploadRequest.instances = [];
	vi.stubGlobal('XMLHttpRequest', UploadRequest);
});
afterEach(() => {
	vi.unstubAllGlobals();
});

describe('shared file uploads', () => {
	it('reports failed deletion instead of treating a network failure as success', async () => {
		vi.stubGlobal('fetch', vi.fn().mockRejectedValue(new TypeError('Network unavailable')));
		await expect(deleteFileById('test-token', 'saved-file')).rejects.toThrow('Network unavailable');
		vi.stubGlobal(
			'fetch',
			vi
				.fn()
				.mockResolvedValue(
					new Response(JSON.stringify({ detail: 'Access denied' }), { status: 403 })
				)
		);
		await expect(deleteFileById('test-token', 'saved-file')).rejects.toThrow('Access denied');
	});

	it('retains native file metadata and processing options', async () => {
		const file = new File(['report'], 'report.txt');
		const result = uploadFile('test-token', file, { source: 'attachment' }, false);
		const request = UploadRequest.instances[0];
		expect(request.url).toBe('/api/v1/files/?process=false');
		expect(request.headers.get('Authorization')).toBe('Bearer test-token');
		expect(request.data?.get('metadata')).toBe('{"source":"attachment"}');
		expect(request.data?.get('file')).toBe(file);
		request.respond({ id: 'saved' });
		await expect(result).resolves.toEqual({ id: 'saved' });
	});

	it('keeps a workspace upload in its original folder while reporting progress', async () => {
		const scope = { projectId: null, folderId: 'folder-a' };
		const progress = vi.fn();
		const result = uploadWorkspaceFile(
			'test-token',
			scope,
			'reports',
			new File(['report'], 'report.txt'),
			{ onUploadProgress: progress }
		);
		scope.folderId = 'folder-b';
		const request = UploadRequest.instances[0];
		const url = new URL(request.url, 'http://localhost');
		expect(url.searchParams.get('folder_id')).toBe('folder-a');
		expect(url.searchParams.get('directory')).toBe('reports');
		request.upload.onprogress?.({ lengthComputable: true, loaded: 50, total: 100 });
		expect(progress).toHaveBeenLastCalledWith({ loaded: 50, total: 100, percent: 50 });
		request.respond({ path: 'reports/report.txt' });
		await result;
		expect(progress).toHaveBeenLastCalledWith({ loaded: 6, total: 6, percent: 100 });
	});

	it('surfaces quota failures without reporting successful completion', async () => {
		const progress = vi.fn();
		const result = uploadFile('test-token', new File(['report'], 'report.txt'), null, false, {
			onUploadProgress: progress
		});
		UploadRequest.instances[0].respond({ detail: 'Workspace quota exceeded' }, 413);
		await expect(result).rejects.toThrow('Workspace quota exceeded');
		expect(progress).not.toHaveBeenCalled();
	});

	it('cancels an active upload and releases its abort listener', async () => {
		const controller = new AbortController();
		const remove = vi.spyOn(controller.signal, 'removeEventListener');
		const result = uploadFile('test-token', new File(['report'], 'report.txt'), null, false, {
			signal: controller.signal
		});
		controller.abort();
		await expect(result).rejects.toMatchObject({ name: 'AbortError' });
		expect(remove).toHaveBeenCalledWith('abort', expect.any(Function));
	});

	it('does not start a request that was already cancelled', async () => {
		const result = uploadFile('test-token', new File(['report'], 'report.txt'), null, false, {
			signal: AbortSignal.abort()
		});
		await expect(result).rejects.toMatchObject({ name: 'AbortError' });
		expect(UploadRequest.instances).toHaveLength(0);
	});
});
