/** Bounded conversion reuse adapted from DSH's session/version-aware Office cache. */
export class OfficePreviewCache<T> {
	private ready = new Map<string, { value: T; bytes: number }>();
	private pending = new Map<string, Promise<T>>();
	private bytes = 0;
	private epoch = 0;
	private running = 0;

	constructor(private sizeOf: (value: T) => number, private maxBytes = 16 * 1024 * 1024) {}

	/** Scope is already authorized by the frame bridge; bytes identify the exact source version. */
	async read(scope: readonly string[], buffer: ArrayBuffer, render: (buffer: ArrayBuffer) => Promise<T>): Promise<T> {
		const epoch = this.epoch;
		const convert = async (): Promise<T> => {
			if (this.running >= 2) throw new Error('Office preview is busy');
			this.running++;
			try { return await render(buffer); } finally { this.running--; }
		};
		// In insecure browser contexts the existing renderer still works without caching.
		if (!globalThis.crypto?.subtle) return convert();
		const digest = await crypto.subtle.digest('SHA-256', buffer);
		if (epoch !== this.epoch) throw new DOMException('Preview cancelled', 'AbortError');
		const hash = Array.from(new Uint8Array(digest), byte => byte.toString(16).padStart(2, '0')).join('');
		const key = JSON.stringify(['office-preview:1', ...scope, hash]);
		const cached = this.ready.get(key);
		if (cached) {
			this.ready.delete(key);
			this.ready.set(key, cached);
			return cached.value;
		}
		const shared = this.pending.get(key);
		if (shared) return shared;
		const task = Promise.resolve().then(convert).then(value => {
			if (epoch !== this.epoch) return value;
			const bytes = this.sizeOf(value);
			if (bytes <= this.maxBytes) {
				while (this.ready.size >= 6 || this.bytes + bytes > this.maxBytes) {
					const oldest = this.ready.entries().next().value;
					if (!oldest) break;
					this.ready.delete(oldest[0]);
					this.bytes -= oldest[1].bytes;
				}
				this.ready.set(key, { value, bytes });
				this.bytes += bytes;
			}
			return value;
		}).finally(() => {
			if (this.pending.get(key) === task) this.pending.delete(key);
		});
		this.pending.set(key, task);
		return task;
	}

	/** In-flight converters may finish, but cannot repopulate a retired frame's cache. */
	clear(): void {
		this.epoch++;
		this.ready.clear();
		this.pending.clear();
		this.bytes = 0;
	}
}
