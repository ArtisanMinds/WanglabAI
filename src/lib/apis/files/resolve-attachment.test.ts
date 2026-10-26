import { afterEach, describe, expect, it, vi } from 'vitest';
import { resolveDshFileAttachment } from './index';

afterEach(() => {
	vi.unstubAllGlobals();
});

describe('sent-file preview resolution', () => {
	it('resolves the owned immutable reference without reading file content', async () => {
		const request = vi.fn().mockResolvedValue(new Response(JSON.stringify({ id: 'owned-file', created_at: 123 })));
		vi.stubGlobal('fetch', request);
		const reference = { attachmentId: `sha256:${'a'.repeat(64)}`, name: 'report.md', bytes: 42 };
		expect(await resolveDshFileAttachment('test-token', reference)).toBe('owned-file');
		expect(request).toHaveBeenCalledOnce();
		expect(request).toHaveBeenCalledWith(expect.stringContaining('/wanglab/dsh/attachments/resolve'), {
			method: 'POST', headers: { 'Content-Type': 'application/json', Authorization: 'Bearer test-token' },
			body: JSON.stringify(reference)
		});
	});

	it.each([new Response('', { status: 404 }), new Response(JSON.stringify({ id: '../../other-user' }))])(
		'rejects unavailable or invalid resolutions', async (response) => {
			vi.stubGlobal('fetch', vi.fn().mockResolvedValue(response));
			await expect(resolveDshFileAttachment('test-token', {})).rejects.toThrow();
		}
	);
});
