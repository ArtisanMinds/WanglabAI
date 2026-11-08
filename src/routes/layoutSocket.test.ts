import { readFileSync } from 'node:fs';
import { runInNewContext } from 'node:vm';
import { describe, expect, it, vi } from 'vitest';
import { chatCompletionOutcome } from '$lib/utils/chatState';

const layout = readFileSync(new URL('./+layout.svelte', import.meta.url), 'utf8');
const setupSocketOwner = layout.slice(
	layout.indexOf('const setupSocket = async'),
	layout.indexOf('const notifiedMessages = new Set()')
);
const chatEventHandlerOwner = layout.slice(
	layout.indexOf('const chatEventHandler = async'),
	layout.indexOf('const TOKEN_EXPIRY_BUFFER')
);

interface SocketOptions {
	auth:
		| { token: string | undefined }
		| ((callback: (auth: { token: string | undefined }) => void) => void);
}

describe('root socket authentication', () => {
	it('uses the current token for each handshake on the existing socket', async () => {
		const localStorage = { token: undefined as string | undefined };
		const client = { on: vi.fn() };
		const io = vi.fn((_url: string | undefined, _options: SocketOptions) => client);
		const socket = { set: vi.fn() };
		const getVersion = vi.fn();
		const setupSocket = runInNewContext(`${setupSocketOwner}; setupSocket;`, {
			localStorage,
			io,
			socket,
			getVersion,
			WEBUI_BASE_URL: ''
		}) as (enableWebsocket: boolean) => Promise<void>;

		await setupSocket(true);
		const options = io.mock.calls[0][1];
		const handshake = () => {
			let credentials: { token: string | undefined } | undefined;
			if (typeof options.auth === 'function')
				options.auth((auth) => {
					credentials = auth;
				});
			else credentials = options.auth;
			return credentials;
		};

		for (const token of [undefined, 'signed-in-token', 'replacement-token', undefined]) {
			localStorage.token = token;
			expect(handshake()).toEqual({ token });
		}
		expect(io).toHaveBeenCalledOnce();
		expect(socket.set).toHaveBeenCalledOnce();
		expect(socket.set).toHaveBeenCalledWith(client);
		expect(getVersion).not.toHaveBeenCalled();
	});
});

describe('completion notifications while the sidebar loads', () => {
	it.each([
		{ chats: null, title: undefined, expected: 'New Chat' },
		{ chats: [], title: undefined, expected: 'New Chat' },
		{
			chats: [{ id: 'finished-chat', title: 'Saved title' }],
			title: undefined,
			expected: 'Saved title'
		},
		{ chats: null, title: 'Completion title', expected: 'Completion title' }
	])(
		'notifies using $expected without waiting for chat-list initialization',
		async ({ chats, title, expected }) => {
			const custom = vi.fn();
			const reconcileChatStates = vi.fn();
			const applyChatOutcome = vi.fn();
			const chatEventHandler = runInNewContext(`${chatEventHandlerOwner}; chatEventHandler;`, {
				$chats: chats,
				$chatId: 'current-chat',
				$settings: {},
				$isLastActiveTab: true,
				$playingNotificationSound: false,
				$i18n: { t: (key: string) => key },
				document: { visibilityState: 'visible' },
				navigator: { userActivation: { hasBeenActive: false } },
				notifiedMessages: new Set(),
				reconcileChatStates,
				applyChatOutcome,
				chatCompletionOutcome,
				removeDetails: (content: string) => content,
				completionNotificationContent: (content: string) => content,
				toast: { custom },
				NotificationToast: {}
			}) as (event: unknown) => Promise<void>;

			await expect(
				chatEventHandler({
					chat_id: 'finished-chat',
					message_id: 'finished-message',
					data: {
						type: 'chat:completion',
						data: { done: true, content: 'Finished response', title }
					}
				})
			).resolves.toBeUndefined();

			expect(reconcileChatStates).toHaveBeenCalledWith(['finished-chat']);
			expect(applyChatOutcome).toHaveBeenCalledWith('finished-chat', 'done');
			expect(custom).toHaveBeenCalledOnce();
			expect(custom.mock.calls[0][1].componentProps).toMatchObject({
				chatId: 'finished-chat',
				title: expected,
				content: 'Finished response'
			});
		}
	);
});

describe('sidebar run outcome from socket events', () => {
	it('records failures and cancellations in every tab, even with notifications off', async () => {
		const applyChatOutcome = vi.fn();
		const custom = vi.fn();
		const chatEventHandler = runInNewContext(`${chatEventHandlerOwner}; chatEventHandler;`, {
			$chats: [],
			$chatId: 'current-chat',
			$settings: { chatNotifications: false },
			$isLastActiveTab: false,
			reconcileChatStates: vi.fn(),
			applyChatOutcome,
			chatCompletionOutcome,
			toast: { custom }
		}) as (event: unknown) => Promise<void>;

		await chatEventHandler({
			chat_id: 'failed-chat',
			data: { type: 'chat:message:error', data: { error: { content: 'upstream 502' } } }
		});
		await chatEventHandler({
			chat_id: 'blocked-chat',
			data: { type: 'chat:completion', data: { done: true, finish_reason: 'blocked' } }
		});
		await chatEventHandler({
			chat_id: 'stopped-chat',
			data: { type: 'chat:completion', data: { done: true, finish_reason: 'aborted' } }
		});
		await chatEventHandler({
			chat_id: 'streaming-chat',
			data: { type: 'chat:completion', data: { done: false, content: 'partial' } }
		});
		expect(applyChatOutcome.mock.calls).toEqual([
			['failed-chat', 'failed'],
			['blocked-chat', 'failed'],
			['stopped-chat', 'cancelled']
		]);
		expect(custom).not.toHaveBeenCalled();
	});
});
