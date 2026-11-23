import type { LayoutRequest, Point } from '$lib/workers/graphLayout';

export type Layout = Map<string, Point>;

const LIMIT = 24;
const layouts = new Map<string, Layout | Promise<Layout>>();
const pending = new Map<number, { resolve: (points: Point[]) => void; reject: (reason: unknown) => void }>();
let worker: Worker | undefined;
let sequence = 0;

const GRAPH_TTL = 90_000;
const graphCache = new Map<string, { data: unknown; at: number }>();

export function getCachedGraph<T>(key: string): T | null {
	const entry = graphCache.get(key);
	if (!entry) return null;
	if (Date.now() - entry.at > GRAPH_TTL) { graphCache.delete(key); return null; }
	return entry.data as T;
}

export function setCachedGraph(key: string, data: unknown) {
	graphCache.set(key, { data, at: Date.now() });
	if (graphCache.size > 8) graphCache.delete(graphCache.keys().next().value!);
}

/** FNV-1a over node ids, sizes and weighted links: equal graphs reuse one layout. */
export function layoutSignature({ nodes, edges }: LayoutRequest) {
	let hash = 0x811c9dc5;
	const text = `${nodes.map(node => `${node.id}:${node.size}`).join('|')}#${edges.map(edge => `${edge.source}>${edge.target}:${edge.weight ?? 1}`).join('|')}`;
	for (let index = 0; index < text.length; index++) hash = Math.imul(hash ^ text.charCodeAt(index), 0x01000193);
	return `${nodes.length}.${edges.length}.${(hash >>> 0).toString(36)}`;
}

function spawn() {
	const next = new Worker(new URL('../workers/graphLayout.worker.ts', import.meta.url), { type: 'module' });
	next.onmessage = ({ data }: MessageEvent<{ id: number; points: Point[] }>) => {
		pending.get(data.id)?.resolve(data.points);
		pending.delete(data.id);
	};
	next.onerror = event => {
		for (const request of pending.values()) request.reject(new Error(event.message || 'Graph layout failed'));
		pending.clear(); next.terminate(); worker = undefined;
	};
	return next;
}

async function compute(request: LayoutRequest): Promise<Point[]> {
	if (typeof Worker === 'undefined') return (await import('$lib/workers/graphLayout')).atlasLayout(request);
	worker ??= spawn();
	const id = ++sequence;
	const active = worker;
	return new Promise((resolve, reject) => { pending.set(id, { resolve, reject }); active.postMessage({ id, ...request }); });
}

/** Returns the cached layout synchronously when it exists, so reopening a view never waits. */
export function layoutGraph(key: string, request: LayoutRequest): Layout | Promise<Layout> {
	const cached = layouts.get(key);
	if (cached) return cached;
	const result = compute(request).then(points => {
		const layout: Layout = new Map(request.nodes.map((node, index) => [node.id, points[index]]));
		if (layouts.get(key) === result) layouts.set(key, layout);
		return layout;
	}, reason => { layouts.delete(key); throw reason; });
	layouts.set(key, result);
	if (layouts.size > LIMIT) layouts.delete(layouts.keys().next().value!);
	return result;
}
