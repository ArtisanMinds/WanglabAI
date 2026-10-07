import { join } from 'node:path';
import { writeFileAtomic } from '@deepseek-ai/dsh-atomic-write';
import { resolveDshHome } from '@deepseek-ai/dsh-home-paths';

export const name = 'wanglab-gateway-auth';
export const inject = ['connection', 'webServer'];

// The Python gateway authenticates users before proxying to this private
// loopback carrier. Reuse Connection's cookie exchange, without exporting the
// launch token or duplicating DSH's signing/verification implementation.
export async function apply(ctx) {
	if (ctx.webServer.host !== '127.0.0.1') {
		throw new Error('WangH gateway authentication requires a loopback DSH server');
	}
	const authority = `127.0.0.1:${ctx.webServer.port}`;
	const path = join(resolveDshHome(), 'gateway-auth.json');
	let pending = Promise.resolve();
	const renew = async () => {
		const url = new URL(ctx.connection.authenticatedUrl(`http://${authority}/`));
		let cookie;
		ctx.connection.authorizeIndex(
			{ method: 'GET', url: `${url.pathname}${url.search}`, headers: { host: authority } },
			{
				writeHead(status, headers) {
					if (status === 303 && typeof headers['set-cookie'] === 'string') {
						cookie = headers['set-cookie'].split(';', 1)[0];
					}
				},
				end() {}
			}
		);
		if (!cookie || ctx.connection.requestRejection({ headers: { host: authority, cookie } }) !== undefined) {
			throw new Error('DSH did not issue a valid gateway session');
		}
		await writeFileAtomic(path, JSON.stringify({ cookie }) + '\n', { mode: 0o600, dirMode: 0o700 });
	};
	await renew();
	ctx.effect(() => {
		const timer = setInterval(() => {
			pending = pending.then(renew).catch(error => ctx.logger.error(error));
		}, 6 * 60 * 60 * 1000);
		timer.unref();
		return async () => {
			clearInterval(timer);
			await pending;
		};
	}, 'WangH internal gateway session');
}
