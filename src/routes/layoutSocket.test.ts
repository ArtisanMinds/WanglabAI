import { readFileSync } from 'node:fs';
import { runInNewContext } from 'node:vm';
import { describe, expect, it, vi } from 'vitest';

const layout = readFileSync(new URL('./+layout.svelte', import.meta.url), 'utf8');
const setupSocketOwner = layout.slice(
	layout.indexOf('const setupSocket = async'),
	layout.indexOf('const notifiedMessages = new Set()')
);

interface SocketOptions {
	auth: { token: string | undefined } | ((callback: (auth: { token: string | undefined }) => void) => void);
}

describe('root socket authentication', () => {
	it('uses the current token for each handshake on the existing socket', async () => {
		const localStorage = { token: undefined as string | undefined };
		const client = { on: vi.fn() };
		const io = vi.fn((_url: string | undefined, _options: SocketOptions) => client);
		const socket = { set: vi.fn() };
		const getVersion = vi.fn();
		const setupSocket = runInNewContext(`${setupSocketOwner}; setupSocket;`, {
			localStorage, io, socket, getVersion, WEBUI_BASE_URL: ''
		}) as (enableWebsocket: boolean) => Promise<void>;

		await setupSocket(true);
		const options = io.mock.calls[0][1];
		const handshake = () => {
			let credentials: { token: string | undefined } | undefined;
			if (typeof options.auth === 'function') options.auth(auth => { credentials = auth; });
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
