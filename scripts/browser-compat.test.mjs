import assert from 'node:assert/strict';
import { readFile, stat } from 'node:fs/promises';
import test from 'node:test';
import vm from 'node:vm';
import { transformSync } from 'esbuild';
import { buildBrowserCompat } from './build-browser-compat.mjs';

const asset = new URL('../backend/open_webui/static/loader.js', import.meta.url);
const staticAsset = new URL('../static/static/loader.js', import.meta.url);
const loader = await readFile(asset, 'utf8');

function realm({ legacy = false } = {}) {
	function Signal() {
		throw new TypeError('Illegal constructor');
	}
	Signal.prototype = AbortSignal.prototype;
	if (!legacy) Signal.any = AbortSignal.any;
	const context = vm.createContext({ AbortController, AbortSignal: Signal, DOMException });
	if (legacy) {
		vm.runInContext(
			`
			delete Promise.withResolvers;
			delete Array.prototype.toSorted;
			delete Set.prototype.intersection;
			delete Symbol.dispose;
			delete Symbol.asyncDispose;
		`,
			context
		);
	}
	return context;
}

test('generated deployment assets are fresh and identical without rewriting', async () => {
	const before = await stat(asset);
	await buildBrowserCompat({ check: true });
	assert.equal((await stat(asset)).mtimeMs, before.mtimeMs);
	assert.equal(await readFile(staticAsset, 'utf8'), loader);
	assert.match(loader, /Copyright \(c\) 2014-2025 Denis Pushkarev/);
});

test('native APIs survive initialization and repeated script execution', () => {
	const context = realm();
	vm.runInContext(
		`globalThis.originals = [Promise.withResolvers, Array.prototype.toSorted,
		Set.prototype.intersection, AbortSignal.any]`,
		context
	);
	vm.runInContext(loader, context);
	assert.equal(
		vm.runInContext(
			`originals.every((original, index) => original ===
		[Promise.withResolvers, Array.prototype.toSorted, Set.prototype.intersection, AbortSignal.any][index])`,
			context
		),
		true
	);
	vm.runInContext(
		'globalThis.dispose = Symbol.dispose; globalThis.asyncDispose = Symbol.asyncDispose',
		context
	);
	vm.runInContext(loader, context);
	assert.equal(
		vm.runInContext('dispose === Symbol.dispose && asyncDispose === Symbol.asyncDispose', context),
		true
	);
});

test('missing collection and promise APIs work with subclassing and immutable sorting', async () => {
	const context = realm({ legacy: true });
	vm.runInContext(loader, context);
	assert.equal(
		await vm.runInContext(
			`(async () => {
		class Deferred extends Promise {}
		const completion = Promise.withResolvers.call(Deferred);
		completion.resolve(42);
		const failure = Promise.withResolvers();
		failure.reject('refused');
		const input = [3, 1, 2];
		return completion.promise instanceof Deferred && await completion.promise === 42
			&& await failure.promise.catch(reason => reason) === 'refused'
			&& input.toSorted().join() === '1,2,3' && input.join() === '3,1,2'
			&& [...new Set([1, 2]).intersection(new Set([2, 3]))].join() === '2';
	})()`,
			context
		),
		true
	);
});

test('AbortSignal.any preserves the first reason and removes every source listener', () => {
	const context = realm({ legacy: true });
	vm.runInContext(loader, context);
	assert.equal(
		vm.runInContext(
			`(() => {
		const first = new AbortController();
		const second = new AbortController();
		let added = 0, removed = 0, events = 0;
		for (const signal of [first.signal, second.signal]) {
			const add = signal.addEventListener.bind(signal);
			const remove = signal.removeEventListener.bind(signal);
			signal.addEventListener = (...args) => { added++; return add(...args); };
			signal.removeEventListener = (...args) => { removed++; return remove(...args); };
		}
		const combined = AbortSignal.any([first.signal, second.signal, first.signal]);
		combined.addEventListener('abort', () => events++);
		const reason = new Error('second stopped');
		second.abort(reason);
		first.abort(new Error('too late'));
		return combined.aborted && combined.reason === reason && events === 1
			&& added === 2 && removed === 2;
	})()`,
			context
		),
		true
	);
});

test('AbortSignal.any handles already aborted, empty, and invalid sources', () => {
	const context = realm({ legacy: true });
	vm.runInContext(loader, context);
	assert.equal(
		vm.runInContext(
			`(() => {
		const pending = new AbortController();
		const stopped = new AbortController();
		const reason = { stopped: true };
		stopped.abort(reason);
		let added = 0;
		pending.signal.addEventListener = () => { added++; };
		const combined = AbortSignal.any([pending.signal, stopped.signal]);
		let invalid = false, missing = false;
		try { AbortSignal.any([pending.signal, {}]); } catch { invalid = true; }
		try { AbortSignal.any(); } catch { missing = true; }
		return combined.aborted && combined.reason === reason && added === 0
			&& !AbortSignal.any([]).aborted && invalid && missing;
	})()`,
			context
		),
		true
	);
});

test('session disposal keys match compiled using declarations', () => {
	const context = realm({ legacy: true });
	vm.runInContext(loader, context);
	const { code } = transformSync(
		`
		class SessionReference {
			released = false;
			[Symbol.dispose]() { this.released = true; }
		}
		const reference = new SessionReference();
		{ using retained = reference; }
		globalThis.disposed = reference.released
			&& Object.getOwnPropertySymbols(SessionReference.prototype).includes(Symbol.dispose)
			&& typeof Symbol.asyncDispose === 'symbol';
	`,
		{ target: 'safari15' }
	);
	vm.runInContext(code, context);
	assert.equal(context.disposed, true);
});
