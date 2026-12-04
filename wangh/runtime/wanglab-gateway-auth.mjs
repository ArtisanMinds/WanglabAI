import { join } from 'node:path';
import { writeFileAtomic } from '@deepseek-ai/dsh-atomic-write';
import { resolveDshHome } from '@deepseek-ai/dsh-home-paths';

export const name = 'wanglab-gateway-auth';
export const inject = ['connection', 'connection.authentication', 'webServer'];

// The Python gateway authenticates users before proxying to this private
// loopback carrier. Reuse the token provider's cookie exchange, without exporting the
// launch token or duplicating DSH's signing/verification implementation.
export async function apply(ctx) {
	if (ctx.webServer.host !== '127.0.0.1') {
		throw new Error('WangH gateway authentication requires a loopback DSH server');
	}
	const authority = `127.0.0.1:${ctx.webServer.port}`;
	const path = join(resolveDshHome(), 'gateway-auth.json');
	let pending = Promise.resolve();
	let disposed = false;
	const renew = async () => {
		if (disposed) return;
		const entries = [];
		ctx.emit(ctx.webServer, 'webserver/entry-url', `http://${authority}/`, entries);
		const entry = entries.find(entry => entry.open);
		if (!entry) throw new Error('DSH token provider did not publish its gateway entry');
		const url = new URL(entry.url);
		let cookie;
		await ctx.waterfall(ctx.webServer, 'webserver/request',
			{ method: 'GET', url: `${url.pathname}${url.search}`, headers: { host: authority } },
			{
				writeHead(status, headers) {
					if (status === 303 && typeof headers['set-cookie'] === 'string') {
						cookie = headers['set-cookie'].split(';', 1)[0];
					}
				},
				end() {}
			},
			async () => {}
		);
		if (disposed) return;
		if (!cookie || !ctx.connection.authentication.authenticate({ headers: { host: authority, cookie } }).peer) {
			throw new Error('DSH did not issue a valid gateway session');
		}
		await writeFileAtomic(path, JSON.stringify({ cookie }) + '\n', { mode: 0o600, dirMode: 0o700 });
	};
	// Token providers finish asynchronously. Follow WebApp's Loader-ready entry
	// discovery without keeping this plugin's activation waiting on the Loader.
	void (ctx.get('loader')?.await() ?? Promise.resolve()).then(() => {
		if (!disposed) pending = pending.then(renew).catch(error => ctx.logger.error(error));
	}).catch(error => ctx.logger.error(error));
	ctx.effect(() => {
		const timer = setInterval(() => {
			pending = pending.then(renew).catch(error => ctx.logger.error(error));
		}, 6 * 60 * 60 * 1000);
		timer.unref();
		return async () => {
			disposed = true;
			clearInterval(timer);
			await pending;
		};
	}, 'WangH internal gateway session');
}
