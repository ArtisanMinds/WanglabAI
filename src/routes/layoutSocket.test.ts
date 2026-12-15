import { readFileSync } from 'node:fs';
import { runInNewContext } from 'node:vm';
import { describe, expect, it, vi } from 'vitest';
import { chatCompletionOutcome, displayChatTitle } from '$lib/utils/chatState';
import { DSH_WIRE_VERSION, recoverDshRuntimeConnection } from '$lib/utils/dshSurface';

const layout = readFileSync(new URL('./+layout.svelte', import.meta.url), 'utf8');
const setupSocketOwner = layout.slice(
	layout.indexOf('const setupSocket = async'),
	layout.indexOf('const notifiedMessages = new Set()')
);
const chatEventHandlerOwner = layout.slice(
	layout.indexOf('const chatEventHandler = async'),
	layout.indexOf('const TOKEN_EXPIRY_BUFFER')
);
const unregisterServiceWorkersOwner = layout.slice(
	layout.indexOf('const unregisterServiceWorkers = async'),
	layout.indexOf('const showRuntimeUpdate =')
);

describe('embedded reader startup', () => {
	const html = readFileSync(new URL('../app.html', import.meta.url), 'utf8');
	const startup = [...html.matchAll(/<script>([\s\S]*?)<\/script>/g)]
		.find(([, script]) => script.includes('splash-screen'))![1];

	it.each([
		['/pdf-reader', true, false],
		['/pdf-reader', false, true],
		['/', true, true],
		['/', false, true]
	] as const)('loads the app logo on %s with embedded=%s only when appropriate', (pathname, embedded, showLogo) => {
		const window = { parent: {} as object, matchMedia: () => ({ matches: true, addListener: vi.fn() }) };
		if (!embedded) window.parent = window;
		const classList = new Set<string>();
		const appendChild = vi.fn();
		const prepend = vi.fn();
		runInNewContext(startup, {
			window, location: { pathname }, localStorage: { theme: 'system' },
			document: {
				documentElement: { classList: { add: (name: string) => classList.add(name), contains: (name: string) => classList.has(name) } },
				head: { appendChild },
				querySelector: () => ({ setAttribute: vi.fn() }),
				createElement: () => ({ setAttribute: vi.fn() }),
				addEventListener: (_type: string, ready: () => void) => ready(),
				getElementById: () => ({ prepend })
			}
		});
		expect(classList.has('dark')).toBe(true);
		expect(appendChild).toHaveBeenCalledTimes(Number(showLogo));
		expect(prepend).toHaveBeenCalledTimes(Number(showLogo));
		if (showLogo) expect(prepend.mock.calls[0][0].src).toBe('/static/splash-dark.png');
	});
});

describe('service workers during a WebUI refresh', () => {
	it('preserves only the native Office worker in its exact versioned scope', async () => {
		const origin = 'https://fixture.example';
		const officeScope = `${origin}/onlyoffice/9.2.1-a123/`;
		const registration = (scope: string, scriptURL: string, state = 'active') => ({
			scope, [state]: { scriptURL }, unregister: vi.fn(async () => true)
		});
		const native = ['active', 'waiting', 'installing'].map(state => registration(
			officeScope, `${officeScope}document_editor_service_worker.js`, state
		));
		const others = [
			registration(`${origin}/`, `${origin}/service-worker.js`),
			registration(officeScope, `${officeScope}other.js`),
			registration(`${origin}/onlyoffice/`, `${origin}/onlyoffice/document_editor_service_worker.js`),
			registration(`${origin}/other/9.2.1-a123/`, `${origin}/other/9.2.1-a123/document_editor_service_worker.js`),
			registration(officeScope, `${officeScope}document_editor_service_worker.js?other=1`)
		];
		const unregister = runInNewContext(`${unregisterServiceWorkersOwner}; unregisterServiceWorkers;`, {
			URL, location: { origin }, navigator: { serviceWorker: {
				getRegistrations: async () => [...native, ...others]
			} }
		}) as () => Promise<boolean>;
		expect(await unregister()).toBe(true);
		for (const r of native) expect(r.unregister).not.toHaveBeenCalled();
		for (const r of others) expect(r.unregister).toHaveBeenCalledOnce();
	});
});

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

describe('resident surface socket recovery', () => {
	async function bench(readVersion: () => Promise<unknown>, compatible = true) {
		const handlers = new Map<string, (...args: unknown[]) => void>();
		const client = { connected: true, emit: vi.fn(), on: (event: string, callback: (...args: unknown[]) => void) => handlers.set(event, callback) };
		const dispatchEvent = vi.fn();
		const showRuntimeUpdate = vi.fn();
		const context = {
			io: () => client, socket: { set: vi.fn() },
			localStorage: { token: 'fixture-token', getItem: () => 'fixture-token' },
			getVersion: readVersion, recoverDshRuntimeConnection, DSH_WIRE_VERSION,
			runtimeWireCompatible: compatible, runtimeVersionCheck: 0,
			startupController: new AbortController(),
			window: { dispatchEvent }, Event, CustomEvent,
			setInterval: vi.fn(), clearInterval: vi.fn(), heartbeatInterval: null,
			WEBUI_BASE_URL: '',
			WEBUI_VERSION: { set: vi.fn() }, WEBUI_DEPLOYMENT_ID: { set: vi.fn() },
			reconcileChatStates: vi.fn(), showRuntimeUpdate, toast: { dismiss: vi.fn() }
		};
		const setup = runInNewContext(`${setupSocketOwner}; setupSocket;`, context) as (enabled: boolean) => Promise<void>;
		await setup(true);
		return { handlers, client, context, events: () => dispatchEvent.mock.calls.map(([event]) => event.type as string) };
	}

	it('dispatches recovery and rejoins on the actual connect handler before delayed version metadata', async () => {
		let settle!: (value: unknown) => void;
		const version = new Promise((resolve) => { settle = resolve; });
		const b = await bench(() => version);
		b.handlers.get('connect')!();
		expect(b.events()).toEqual(['wangh:connection-restored']);
		expect(b.client.emit).toHaveBeenCalledWith('user-join', { auth: { token: 'fixture-token' } });
		expect(b.context.setInterval).toHaveBeenCalledOnce();
		settle({ dsh_wire_version: 'rc1', build_hash: 'new-build' });
		await vi.waitFor(() => { expect(b.events()).toContain('wangh:runtime-version'); });
		expect(b.events().filter(event => event === 'wangh:connection-restored')).toHaveLength(1);
		expect(b.context.showRuntimeUpdate).not.toHaveBeenCalled();
	});

	it('keeps recovery dispatched when the version endpoint fails', async () => {
		const b = await bench(async () => { throw new Error('metadata unavailable'); });
		b.handlers.get('connect')!();
		await Promise.resolve();
		await Promise.resolve();
		expect(b.events()).toEqual(['wangh:connection-restored']);
		expect(b.context.runtimeWireCompatible).toBe(true);
	});

	it('only holds recovery for an explicitly incompatible wire and resumes when it matches', async () => {
		const b = await bench(async () => ({ dsh_wire_version: 'rc1' }), false);
		b.handlers.get('connect')!();
		expect(b.events()).toEqual([]);
		await vi.waitFor(() => { expect(b.events()).toEqual(['wangh:runtime-version', 'wangh:connection-restored']); });
		expect(b.context.toast.dismiss).toHaveBeenCalledWith('wanglab-runtime-update');
	});
});

describe('completion notifications while the sidebar loads', () => {
	it.each([[false, false], [true, false], [false, true], [true, true]])('notifies once (server first: %s, manual dismiss: %s)', async (serverFirst, manualDismiss) => {
		const custom = vi.fn();
		const handler = runInNewContext(`${chatEventHandlerOwner}; chatEventHandler;`, {
			$chats: [], $chatId: 'another-chat', $settings: {}, $isLastActiveTab: true,
			$playingNotificationSound: false, $i18n: { t: (key: string) => key },
			document: { visibilityState: 'hidden' },
			sessionStorage: { getItem: () => 'dsh.wangh:user-a:old-chat.dsh-notification.v4' }, dshUserStoragePrefix: (id: string) => `dsh.wangh:${id}:`,
			localStorage: { getItem: (key: string) => key === 'dsh.wangh:user-a:old-chat.dsh-notification.v4' ? JSON.stringify({requireInteraction: manualDismiss}) : null },
			navigator: { userActivation: { hasBeenActive: false } },
			$user: {id:'user-a'}, notifiedMessages: new Set(), reconcileChatStates: vi.fn(), applyChatOutcome: vi.fn(),
			chatCompletionOutcome, displayChatTitle, removeDetails: (content: string) => content,
			completionNotificationContent: (content: string) => content,
			toast: { custom }, NotificationToast: {}
		}) as (event: unknown) => Promise<void>;
		const completion = { chat_id: 'finished-chat', data: { type: 'chat:completion', data: {
			done: true, notification_id: 'dsh:native-a:2', content: 'Finished', finish_reason: 'completed'
		} } };
		const server = { ...completion, message_id: 'receipt-id' };
		const iframe = { ...completion, data: { ...completion.data, data: { ...completion.data.data, requireInteraction: manualDismiss } } };
		for (const event of serverFirst ? [server, iframe] : [iframe, server]) await handler(event);
		expect(custom).toHaveBeenCalledOnce();
		expect(custom.mock.calls[0][1].duration).toBe(manualDismiss ? Infinity : 15000);
		await handler({ ...completion, data: { ...completion.data, data: { ...completion.data.data, notification_id: 'dsh:native-a:3' } } });
		expect(custom).toHaveBeenCalledTimes(2);
	});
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
				$user: null, notifiedMessages: new Set(),
				reconcileChatStates,
				applyChatOutcome,
				chatCompletionOutcome,
				displayChatTitle,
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
