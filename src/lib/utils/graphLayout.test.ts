import { describe, expect, it } from 'vitest';
import { layoutGraph, layoutSignature } from './graphLayout';
import { atlasLayout } from '$lib/workers/graphLayout';

const graph = (count: number) => ({
	nodes: Array.from({ length: count }, (_, index) => ({ id: `n${index}`, size: 3 + (index % 12) })),
	edges: Array.from({ length: count }, (_, index) => ({ source: `n${index}`, target: `n${(index * 7 + 3) % count}`, weight: 1 + (index % 3) }))
});

describe('graph layout', () => {
	it('places every node at a finite, distinct point and reuses the result', async () => {
		const request = graph(120);
		const pending = layoutGraph('test|knowledge', request);
		expect(pending).toBeInstanceOf(Promise);
		const layout = await pending;
		expect(layout.size).toBe(120);
		expect([...layout.values()].every(([x, y]) => Number.isFinite(x) && Number.isFinite(y))).toBe(true);
		expect(new Set([...layout.values()].map(point => point.join())).size).toBe(120);
		expect(layoutGraph('test|knowledge', request)).toBe(layout);
	});

	it('lays out the same graph identically', () => {
		expect(atlasLayout(graph(200))).toEqual(atlasLayout(graph(200)));
	});

	it('keeps node discs apart', () => {
		const request = graph(400);
		const points = atlasLayout(request);
		let worst = 0;
		for (let a = 0; a < points.length; a++) for (let b = a + 1; b < points.length; b++) {
			const gap = Math.hypot(points[a][0] - points[b][0], points[a][1] - points[b][1]) - request.nodes[a].size - request.nodes[b].size;
			worst = Math.min(worst, gap);
		}
		expect(worst).toBeGreaterThan(-1);
	});

	it('changes the signature when the graph changes', () => {
		const request = graph(10);
		expect(layoutSignature(request)).toBe(layoutSignature(graph(10)));
		expect(layoutSignature({ ...request, edges: request.edges.slice(1) })).not.toBe(layoutSignature(request));
		expect(layoutSignature({ ...request, edges: request.edges.map(edge => ({ ...edge, weight: 5 })) })).not.toBe(layoutSignature(request));
	});
});
