import { webcrypto } from 'node:crypto';
import { afterEach, expect, it, vi } from 'vitest';
import { OfficePreviewCache } from './officePreviewCache';

afterEach(() => {
	vi.unstubAllGlobals();
});

it('coalesces identical conversions while separating sessions and source versions', async () => {
	vi.stubGlobal('crypto', webcrypto);
	const cache = new OfficePreviewCache<string>(value => value.length);
	const convert = vi.fn(async () => 'preview');
	const first = new Uint8Array([1, 2]).buffer;
	const second = new Uint8Array([1, 3]).buffer;
	await Promise.all([cache.read(['session-a', 'file.docx'], first, convert), cache.read(['session-a', 'file.docx'], first, convert)]);
	expect(convert).toHaveBeenCalledTimes(1);
	await cache.read(['session-a', 'file.docx'], first, convert);
	expect(convert).toHaveBeenCalledTimes(1);
	await cache.read(['session-b', 'file.docx'], first, convert);
	await cache.read(['session-a', 'file.docx'], second, convert);
	expect(convert).toHaveBeenCalledTimes(3);
});

it('bounds retained bytes and retries failed conversions', async () => {
	vi.stubGlobal('crypto', webcrypto);
	const cache = new OfficePreviewCache<string>(value => value.length, 10);
	const convert = vi.fn(async () => '123456');
	const bytes = new Uint8Array([1]).buffer;
	await cache.read(['a'], bytes, convert);
	await cache.read(['b'], bytes, convert);
	await cache.read(['a'], bytes, convert);
	expect(convert).toHaveBeenCalledTimes(3);
	const retry = vi.fn().mockRejectedValueOnce(new Error('bad document')).mockResolvedValue('ok');
	await expect(cache.read(['failed'], bytes, retry)).rejects.toThrow('bad document');
	await expect(cache.read(['failed'], bytes, retry)).resolves.toBe('ok');
});

it('does not retain a conversion completed after the frame is cleared', async () => {
	vi.stubGlobal('crypto', webcrypto);
	const cache = new OfficePreviewCache<string>(value => value.length);
	let complete!: (value: string) => void;
	const convert = vi.fn(() => new Promise<string>(resolve => { complete = resolve; }));
	const bytes = new Uint8Array([1]).buffer;
	const pending = cache.read(['a'], bytes, convert);
	await vi.waitFor(() => expect(convert).toHaveBeenCalledTimes(1));
	cache.clear();
	complete('old preview');
	await pending;
	const fresh = vi.fn(async () => 'fresh preview');
	await expect(cache.read(['a'], bytes, fresh)).resolves.toBe('fresh preview');
	expect(fresh).toHaveBeenCalledTimes(1);
});
