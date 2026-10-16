import 'core-js/es/promise/with-resolvers.js';
import 'core-js/actual/symbol/dispose.js';
import 'core-js/actual/symbol/async-dispose.js';
import 'core-js/es/array/to-sorted.js';
import 'core-js/es/set/intersection.js';

if (typeof AbortSignal.any !== 'function') {
	const aborted = Object.getOwnPropertyDescriptor(AbortSignal.prototype, 'aborted').get;
	Object.defineProperty(AbortSignal, 'any', {
		configurable: true,
		writable: true,
		value: function any(signals) {
			const sources = [...new Set([...signals])];
			for (const signal of sources) aborted.call(signal);
			const controller = new AbortController();
			for (const signal of sources) {
				if (signal.aborted) {
					controller.abort(signal.reason);
					return controller.signal;
				}
			}
			const listeners = new Map();
			for (const signal of sources) {
				const listener = () => {
					for (const [source, callback] of listeners) {
						source.removeEventListener('abort', callback);
					}
					listeners.clear();
					controller.abort(signal.reason);
				};
				listeners.set(signal, listener);
				signal.addEventListener('abort', listener, { once: true });
			}
			return controller.signal;
		}
	});
}
