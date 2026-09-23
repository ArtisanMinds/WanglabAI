import { afterEach, describe, expect, it, vi } from 'vitest';

import { openNativeChat } from './index';

afterEach(() => {
	vi.restoreAllMocks();
	vi.unstubAllGlobals();
});

describe('opening historical conversations', () => {
	it.each(['deadline', 'navigation'])('rejects a pending opening request after %s cancellation', async (source) => {
		const deadline = new AbortController();
		const navigation = new AbortController();
		vi.spyOn(AbortSignal, 'timeout').mockReturnValue(deadline.signal);
		vi.stubGlobal('fetch', vi.fn((_url, options: RequestInit) => new Promise<Response>((_resolve, reject) => {
			options.signal?.addEventListener('abort', () => reject(options.signal?.reason), { once: true });
		})));
		const request = openNativeChat('token', 'chat-1', navigation.signal);
		const error = source === 'deadline'
			? new DOMException('Conversation loading timed out', 'TimeoutError')
			: new DOMException('Conversation changed', 'AbortError');
		const rejection = expect(request).rejects.toBe(error);
		(source === 'deadline' ? deadline : navigation).abort(error);
		await rejection;
		expect(AbortSignal.timeout).toHaveBeenCalledWith(30_000);
	});

	it('returns the saved conversation and its workspace without fetching history again', async () => {
		const chat = { id: 'chat-1', title: 'Saved conversation', workspace: { chatId: 'chat-1' } };
		const fetchMock = vi.fn().mockResolvedValue(new Response(JSON.stringify(chat)));
		vi.stubGlobal('fetch', fetchMock);
		await expect(openNativeChat('token', 'chat-1', new AbortController().signal)).resolves.toEqual(chat);
		expect(fetchMock).toHaveBeenCalledTimes(1);
	});
});
