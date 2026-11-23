import Graph from 'graphology';
import forceAtlas2 from 'graphology-layout-forceatlas2';
import noverlap from 'graphology-layout-noverlap';

export type LayoutRequest = { nodes: Array<{ id: string; size: number }>; edges: Array<{ source: string; target: string; weight?: number }> };
export type Point = [number, number];

const GAP = 3;

/** Seeded mulberry32, so one graph always starts from the same scatter. */
function random(seed: number) {
	return () => {
		seed = (seed + 0x6d2b79f5) | 0;
		let value = Math.imul(seed ^ (seed >>> 15), 1 | seed);
		value = (value + Math.imul(value ^ (value >>> 7), 61 | value)) ^ value;
		return ((value ^ (value >>> 14)) >>> 0) / 4294967296;
	};
}

/** ForceAtlas2 then noverlap; sizes are node radii in pixels and the result is in the same unit. */
export function atlasLayout({ nodes, edges }: LayoutRequest): Point[] {
	const graph = new Graph({ type: 'undirected' });
	const next = random(nodes.length * 7919 + edges.length);
	const spread = Math.sqrt(nodes.length) * 10;
	for (const node of nodes) graph.mergeNode(node.id, { x: (next() - .5) * spread, y: (next() - .5) * spread, size: node.size });
	for (const { source, target, weight = 1 } of edges) {
		if (source === target || !graph.hasNode(source) || !graph.hasNode(target)) continue;
		graph.updateEdge(source, target, attributes => ({ weight: (attributes.weight ?? 0) + weight }));
	}
	const order = graph.order;
	if (order > 1) {
		// Theta 1.2 at large scale trades a little accuracy for significant speed; below 400 use the tighter default.
		const theta = order > 400 ? 1.2 : 1.0;
		forceAtlas2.assign(graph, {
			iterations: order < 150 ? 160 : order < 400 ? 120 : 90,
			getEdgeWeight: 'weight',
			settings: { ...forceAtlas2.inferSettings(graph), barnesHutOptimize: order > 100, barnesHutTheta: theta, edgeWeightInfluence: .5 }
		});
		// Strong gravity still leaves unlinked nodes far out; fold them onto the rim of the linked body.
		const linked = graph.filterNodes(node => graph.degree(node) > 0);
		const rim = 1.08 * Math.max(0, ...linked.map(node => Math.hypot(graph.getNodeAttribute(node, 'x'), graph.getNodeAttribute(node, 'y'))));
		if (rim) graph.forEachNode((node, { x, y }) => {
			const distance = Math.hypot(x, y);
			if (!graph.degree(node) && distance > rim) graph.mergeNodeAttributes(node, { x: x / distance * rim, y: y / distance * rim });
		});
		// Scale to a fixed ink density so pixel radii mean the same at every graph size.
		let [x0, y0, x1, y1] = [Infinity, Infinity, -Infinity, -Infinity];
		let ink = 0;
		graph.forEachNode((_, { x, y, size }) => { x0 = Math.min(x0, x); y0 = Math.min(y0, y); x1 = Math.max(x1, x); y1 = Math.max(y1, y); ink += Math.PI * (size + GAP) ** 2; });
		const scale = Math.sqrt(ink / .08 / Math.max(1e-9, (x1 - x0) * (y1 - y0) || (x1 - x0 + y1 - y0) ** 2));
		graph.updateEachNodeAttributes((_, attributes) => ({ ...attributes, x: (attributes.x - (x0 + x1) / 2) * scale, y: (attributes.y - (y0 + y1) / 2) * scale }));
		// Grow the collision grid with node count to keep candidate pairs local in large graphs.
		noverlap.assign(graph, { maxIterations: order < 100 ? 100 : 60,
			settings: { margin: GAP, ratio: 1, expansion: 1.05, speed: 6, gridSize: Math.max(20, Math.ceil(Math.sqrt(order))) } });
	}
	return nodes.map(node => {
		const { x, y } = graph.getNodeAttributes(node.id);
		return [Math.round(x * 10) / 10, Math.round(y * 10) / 10];
	});
}
