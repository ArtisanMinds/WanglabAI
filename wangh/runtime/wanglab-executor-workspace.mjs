import { posix } from 'node:path';

// Terminals starts every Executor with HOME=/home/user (terminals_backend.py);
// the DSH worker's own home is a different machine and must not leak in.
export const EXECUTOR_HOME = '/home/user';

// Like DSH fs-local (upstream 32004176bf): only a requested path that is `~` or
// starts with `~/` begins at the Executor home. `~user`, later `~` segments,
// POSIX `~\`, cwd values and directory entry names stay literal; the rest of
// the spelling is kept so `..` after a symlink still resolves physically.
export function executorHomePath(path) {
	return path === '~' || (typeof path === 'string' && path.startsWith('~/'))
		? `${EXECUTOR_HOME}${path.slice(1)}` : path;
}

// A folder move changes execution, while the native session keeps its original
// history cwd. Translate only that server-authorized default cwd and children.
export function executionPath(path, route) {
	if (typeof path !== 'string' || typeof route?.native_cwd !== 'string'
		|| typeof route.cwd !== 'string' || !posix.isAbsolute(path)
		|| path.includes('\0') || path.includes('\\') || path.split('/').includes('..')) return path;
	const relative = posix.relative(route.native_cwd, path);
	return relative === '' || (relative !== '..' && !relative.startsWith('../') && !posix.isAbsolute(relative))
		? posix.join(route.cwd, relative) : path;
}

export function executionCwd(path, route) {
	// Import receipts resolve renamed directories on the Executor. Preserve
	// their original address rather than erasing that identity on the worker.
	return route?.workspace_imported === true ? path : executionPath(path, route);
}

export function executionSpec(spec, route) {
	const cwd = executionCwd(spec.cwd, route);
	if (executionPath(spec.cwd, route) === spec.cwd) return spec;
	const argv = [...spec.argv];
	// DSH's sandbox runner has already built its grants from the native header.
	// Keep the same grants and move only their workspace path, never command text.
	if (argv[0]?.split('/').at(-1) === 'landlock-run') {
		for (let index = 1; index < argv.length && argv[index] !== '--'; index++) {
			if (argv[index] === '--rw' && index + 1 < argv.length) {
				argv[index + 1] = executionPath(argv[index + 1], route);
				index++;
			}
		}
	}
	return { ...spec, cwd, argv };
}
