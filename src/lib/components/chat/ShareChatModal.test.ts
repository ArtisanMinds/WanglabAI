import { readFileSync } from 'node:fs';
import ts from 'typescript';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import en from '$lib/i18n/locales/en-US/translation.json';
import zh from '$lib/i18n/locales/zh-CN/translation.json';

const source = readFileSync(new URL('./ShareChatModal.svelte', import.meta.url), 'utf8');
const script = source.match(/<script lang="ts">([\s\S]*?)<\/script>/)?.[1];
if (!script) throw new Error('ShareChatModal instance script is missing');

const instance = ts
	.transpileModule(script, {
		compilerOptions: { target: ts.ScriptTarget.ES2022, module: ts.ModuleKind.ESNext },
		transformers: {
			before: [
				(context) => (root) =>
					ts.visitEachChild(
						root,
						(node) => {
							if (ts.isImportDeclaration(node)) return undefined;
							if (ts.isVariableStatement(node)) {
								return context.factory.updateVariableStatement(
									node,
									undefined,
									node.declarationList
								);
							}
							return node;
						},
						context
					)
			]
		}
	})
	.outputText.replace(/export\s*\{\s*\};?\s*$/, '');

const createInstance = new Function(
	'dependencies',
	`
	const { getContext, onDestroy, getChatById, shareChatById, deleteSharedChatById, copyToClipboard, toast, $i18n } = dependencies;
	${instance}
	return {
		open(id) { chatId = id; show = true; observeChat(show, chatId); },
		close() { show = false; observeChat(show, chatId); },
		copyShareLink, updateShare,
		state() { return { show, chat, busy, loading, loadError }; }
	};
`
);

const deferred = <T>() => {
	let resolve!: (value: T) => void;
	let reject!: (error: unknown) => void;
	const promise = new Promise<T>((done, fail) => {
		resolve = done;
		reject = fail;
	});
	return { promise, resolve, reject };
};
const flush = async () => {
	for (let i = 0; i < 5; i += 1) await Promise.resolve();
};

let mocks;
let modal;
beforeEach(() => {
	vi.stubGlobal('localStorage', { token: 'owner-token' });
	vi.stubGlobal('window', { location: { origin: 'https://wanglab.example' } });
	vi.stubGlobal('navigator', { userAgent: 'Chrome', clipboard: {} });
	mocks = {
		getContext: vi.fn(),
		onDestroy: vi.fn(),
		getChatById: vi.fn(async (_token, id) => ({ id, share_id: null })),
		shareChatById: vi.fn(async () => ({ id: 'snapshot-1' })),
		deleteSharedChatById: vi.fn(async () => true),
		copyToClipboard: vi.fn(async () => true),
		toast: { success: vi.fn(), error: vi.fn() },
		$i18n: { t: (value) => value }
	};
	modal = createInstance(mocks);
});
afterEach(() => {
	vi.unstubAllGlobals();
});

describe('existing share dialog lifecycle', () => {
	it('loads once per open and discards metadata from a previous conversation', async () => {
		const first = deferred<object>();
		const second = deferred<object>();
		mocks.getChatById.mockReturnValueOnce(first.promise).mockReturnValueOnce(second.promise);
		modal.open('chat-a');
		modal.open('chat-a');
		expect(mocks.getChatById).toHaveBeenCalledTimes(1);
		const oldSignal = mocks.getChatById.mock.calls[0][2];
		modal.open('chat-b');
		expect(oldSignal.aborted).toBe(true);
		first.resolve({ id: 'chat-a', share_id: 'old-snapshot' });
		await flush();
		expect(modal.state()).toMatchObject({ chat: null, loading: true });
		second.resolve({ id: 'chat-b', share_id: null });
		await flush();
		expect(modal.state()).toMatchObject({ chat: { id: 'chat-b' }, loading: false });
	});

	it('ignores a closed dialog response without reporting an error', async () => {
		const pending = deferred<object>();
		mocks.getChatById.mockReturnValueOnce(pending.promise);
		modal.open('chat-a');
		modal.close();
		pending.reject(new Error('Aborted'));
		await flush();
		expect(modal.state()).toMatchObject({ show: false, chat: null, loadError: '' });
		expect(mocks.toast.error).not.toHaveBeenCalled();
	});

	it('prevents duplicate sharing and waits for clipboard success before closing', async () => {
		const copying = deferred<boolean>();
		mocks.copyToClipboard.mockReturnValueOnce(copying.promise);
		modal.open('chat-a');
		await flush();
		const sharing = modal.copyShareLink();
		await modal.copyShareLink();
		await flush();
		expect(mocks.shareChatById).toHaveBeenCalledTimes(1);
		expect(mocks.shareChatById).toHaveBeenCalledWith('owner-token', 'chat-a');
		expect(mocks.copyToClipboard).toHaveBeenCalledWith('https://wanglab.example/s/snapshot-1');
		expect(modal.state()).toMatchObject({ show: true, busy: 'copy' });
		expect(mocks.toast.success).not.toHaveBeenCalled();
		copying.resolve(true);
		await sharing;
		expect(modal.state().show).toBe(false);
		expect(mocks.toast.success).toHaveBeenCalledTimes(1);
	});

	it('retries copying a generated link without recreating or updating its snapshot', async () => {
		mocks.copyToClipboard.mockResolvedValueOnce(false);
		modal.open('chat-a');
		await flush();
		await modal.copyShareLink();
		expect(modal.state()).toMatchObject({
			show: true,
			busy: null,
			chat: { share_id: 'snapshot-1' }
		});
		expect(mocks.toast.success).not.toHaveBeenCalled();
		expect(mocks.toast.error).toHaveBeenCalledWith('Failed to copy link');
		await modal.copyShareLink();
		expect(mocks.shareChatById).toHaveBeenCalledTimes(1);
		expect(mocks.getChatById).toHaveBeenCalledTimes(1);
		expect(mocks.deleteSharedChatById).not.toHaveBeenCalled();
		expect(modal.state().show).toBe(false);
	});

	it('copies an existing link without any sharing or history request', async () => {
		mocks.getChatById.mockResolvedValueOnce({ id: 'chat-a', share_id: 'existing-snapshot' });
		modal.open('chat-a');
		await flush();
		await modal.copyShareLink();
		expect(mocks.copyToClipboard).toHaveBeenCalledWith(
			'https://wanglab.example/s/existing-snapshot'
		);
		expect(mocks.shareChatById).not.toHaveBeenCalled();
		expect(mocks.getChatById).toHaveBeenCalledTimes(1);
		expect(mocks.deleteSharedChatById).not.toHaveBeenCalled();
		expect(modal.state().chat.share_id).toBe('existing-snapshot');
	});

	it('updates the existing snapshot without deleting the link or copying it', async () => {
		mocks.getChatById.mockResolvedValueOnce({ id: 'chat-a', share_id: 'existing-snapshot' });
		const pending = deferred<object>();
		mocks.shareChatById.mockReturnValueOnce(pending.promise);
		modal.open('chat-a');
		await flush();
		const updating = modal.updateShare();
		await modal.updateShare();
		await modal.copyShareLink();
		expect(modal.state()).toMatchObject({ show: true, busy: 'update' });
		expect(mocks.shareChatById).toHaveBeenCalledTimes(1);
		expect(mocks.shareChatById).toHaveBeenCalledWith('owner-token', 'chat-a');
		pending.resolve({ id: 'existing-snapshot' });
		await updating;
		expect(modal.state()).toMatchObject({
			show: true,
			busy: null,
			chat: { share_id: 'existing-snapshot' }
		});
		expect(mocks.getChatById).toHaveBeenCalledTimes(1);
		expect(mocks.deleteSharedChatById).not.toHaveBeenCalled();
		expect(mocks.copyToClipboard).not.toHaveBeenCalled();
		expect(mocks.toast.success).toHaveBeenCalledWith('Share updated');
	});

	it('keeps the existing link intact after an update failure', async () => {
		mocks.getChatById.mockResolvedValueOnce({ id: 'chat-a', share_id: 'existing-snapshot' });
		mocks.shareChatById.mockRejectedValueOnce({ detail: 'Snapshot update failed' });
		modal.open('chat-a');
		await flush();
		await modal.updateShare();
		expect(modal.state()).toMatchObject({
			show: true,
			busy: null,
			chat: { share_id: 'existing-snapshot' }
		});
		expect(mocks.deleteSharedChatById).not.toHaveBeenCalled();
		expect(mocks.copyToClipboard).not.toHaveBeenCalled();
		expect(mocks.toast.error).toHaveBeenCalledWith('Snapshot update failed');
	});

	it('retains the dialog when snapshot creation fails and never copies an invalid URL', async () => {
		mocks.shareChatById.mockRejectedValueOnce({ detail: 'Snapshot failed' });
		modal.open('chat-a');
		await flush();
		await modal.copyShareLink();
		expect(modal.state()).toMatchObject({ show: true, busy: null, chat: { share_id: null } });
		expect(mocks.copyToClipboard).not.toHaveBeenCalled();
		expect(mocks.toast.error).toHaveBeenCalledWith('Snapshot failed');
	});

	it('does not copy or close a replacement dialog after an old share completes', async () => {
		const pending = deferred<object>();
		mocks.shareChatById.mockReturnValueOnce(pending.promise);
		modal.open('chat-a');
		await flush();
		const sharing = modal.copyShareLink();
		modal.open('chat-b');
		pending.resolve({ id: 'snapshot-a' });
		await sharing;
		await flush();
		expect(modal.state()).toMatchObject({ show: true, chat: { id: 'chat-b', share_id: null } });
		expect(mocks.copyToClipboard).not.toHaveBeenCalled();
		expect(mocks.toast.success).not.toHaveBeenCalled();
		expect(mocks.toast.error).not.toHaveBeenCalled();
	});

	it.each([true, false])(
		'starts Safari clipboard writing in the click and waits for its result (%s)',
		async (copied) => {
			const snapshot = deferred<object>();
			const clipboard = deferred<void>();
			const write = vi.fn((_items: { data: Record<string, Promise<Blob>> }[]) => clipboard.promise);
			vi.stubGlobal('navigator', {
				userAgent: 'Version/18.0 Safari/605.1.15',
				clipboard: { write }
			});
			vi.stubGlobal(
				'ClipboardItem',
				class {
					constructor(readonly data: Record<string, Promise<Blob>>) {}
				}
			);
			mocks.shareChatById.mockReturnValueOnce(snapshot.promise);
			modal.open('chat-a');
			await flush();
			const sharing = modal.copyShareLink();
			expect(write).toHaveBeenCalledTimes(1);
			expect(mocks.toast.success).not.toHaveBeenCalled();
			snapshot.resolve({ id: 'snapshot-safari' });
			const blob = await write.mock.calls[0][0][0].data['text/plain'];
			expect(await blob.text()).toBe('https://wanglab.example/s/snapshot-safari');
			await flush();
			expect(mocks.toast.success).not.toHaveBeenCalled();
			if (copied) clipboard.resolve();
			else clipboard.reject(new Error('Clipboard denied'));
			await sharing;
			expect(modal.state().show).toBe(!copied);
			expect(mocks.toast.success).toHaveBeenCalledTimes(copied ? 1 : 0);
			if (!copied) expect(mocks.toast.error).toHaveBeenCalledWith('Failed to copy link');
		}
	);

	it('copies an existing link on Safari without requesting a fresh snapshot', async () => {
		const write = vi.fn(async (items: { data: Record<string, Promise<Blob>> }[]) => {
			const blob = await items[0].data['text/plain'];
			expect(await blob.text()).toBe('https://wanglab.example/s/existing-snapshot');
		});
		vi.stubGlobal('navigator', { userAgent: 'Version/18.0 Safari/605.1.15', clipboard: { write } });
		vi.stubGlobal(
			'ClipboardItem',
			class {
				constructor(readonly data: Record<string, Promise<Blob>>) {}
			}
		);
		mocks.getChatById.mockResolvedValueOnce({ id: 'chat-a', share_id: 'existing-snapshot' });
		modal.open('chat-a');
		await flush();
		await modal.copyShareLink();
		expect(write).toHaveBeenCalledTimes(1);
		expect(mocks.shareChatById).not.toHaveBeenCalled();
		expect(mocks.getChatById).toHaveBeenCalledTimes(1);
		expect(modal.state().show).toBe(false);
	});

	it('localizes the separate sharing actions in English and Chinese', () => {
		expect(en['Copy Existing Link']).toBe('Copy Existing Link');
		expect(zh['Copy Existing Link']).toBe('复制已有链接');
		expect(en['Update Share']).toBe('Update Share');
		expect(zh['Update Share']).toBe('更新分享');
		expect(en['Create and Copy Link']).toBe('Create and Copy Link');
		expect(zh['Create and Copy Link']).toBe('创建并复制链接');
		expect(en['Share updated']).toBe('Share updated');
		expect(zh['Share updated']).toBe('分享已更新');
	});
});
