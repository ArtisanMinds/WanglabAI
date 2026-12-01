<script lang="ts">
	import { getContext, onMount, onDestroy, tick } from 'svelte';
	import type { Writable } from 'svelte/store';
	import type { i18n as I18n } from 'i18next';
	import type Sigma from 'sigma';
	import type { NodeHoverDrawingFunction, NodeLabelDrawingFunction } from 'sigma/rendering';
	import type { Attributes } from 'graphology-types';
	import type { ForceGraph3DInstance } from '3d-force-graph';
	import { goto } from '$app/navigation';
	import { toast } from 'svelte-sonner';
	import { user } from '$lib/stores';
	import { getLibraryGraph, getLibraryGraphIndexStatus, openGroupShare, type LibraryGraphScope, type LibraryGraphData, type LibraryGraphIndexStatus, type LibraryGraphNode, type LibraryGraphEdge } from '$lib/apis/library';
	import { layoutGraph, layoutSignature, getCachedGraph, setCachedGraph, type Layout } from '$lib/utils/graphLayout';
	import SegmentedControl from '$lib/components/common/SegmentedControl.svelte';
	import Selector from '$lib/components/common/Selector.svelte';
	import Spinner from '$lib/components/common/Spinner.svelte';
	import Tooltip from '$lib/components/common/Tooltip.svelte';
	import Search from '$lib/components/icons/Search.svelte';
	import X from '$lib/components/icons/XMark.svelte';
	import ArrowsPointingOut from '$lib/components/icons/ArrowsPointingOut.svelte';
	import Plus from '$lib/components/icons/Plus.svelte';
	import Minus from '$lib/components/icons/Minus.svelte';
	import Cube from '$lib/components/icons/Cube.svelte';
	const i18n = getContext<Writable<I18n>>('i18n');
	export let paperIds: string[] = [];
	export let scope: LibraryGraphScope = {};
	export let revision = '';
	export let indexRevision = '';
	export let originGroup = '';
	export let onAsk: ((text: string, page: number) => void) | undefined = undefined;
	export let allow3d = false;
	/** Nodes to highlight and frame once the graph is drawn: entities match names or aliases, paperIds match the graph's paper ids. */
	export let focus: { entities?: string[]; paperIds?: string[]; community?: number } | undefined = undefined;
	export let onAnalyze: ((selection: { entities: string[]; paperIds: string[]; community?: number; label: string }) => void) | undefined = undefined;

	type Mode = 'knowledge' | 'authors' | 'citations' | 'co_citations' | 'timeline';
	type Target = { url?: string; viewer_url?: string; share_id?: string; page?: number };
	type Spotlight = { nodes: Set<string>; edges?: Set<string>; labels: boolean } | null;
	type Engine = Awaited<ReturnType<typeof loadEngine>>;
	type ViewState = { selected: LibraryGraphNode | LibraryGraphEdge | null; hidden: Set<string>; activeTheme: number | null };
	const modes: Record<Mode, string> = { knowledge: 'Knowledge', authors: 'Authors', citations: 'References', co_citations: 'Co-citations', timeline: 'Publication timeline' };
	const nodeKinds: Record<Exclude<Mode, 'timeline'>, string[]> = { knowledge: ['knowledge'], authors: ['paper', 'author', 'institution'], citations: ['paper'], co_citations: ['paper'] };
	const edgeKinds: Record<Exclude<Mode, 'timeline'>, string[]> = { knowledge: ['knowledge'], authors: ['authorship', 'affiliation'], citations: ['citation'], co_citations: ['co_citation'] };
	// Any two nodes can sit side by side, so at most three hues carry identity; the rest fold to gray.
	// Themes use all eight validated slots because the theme list names each colour beside the graph.
	const palettes = {
		light: { series: ['#2a78d6', '#eb6834', '#1baf7a'], themes: ['#2a78d6', '#eb6834', '#1baf7a', '#eda100', '#e87ba4', '#008300', '#6250d6', '#e34948'],
			other: '#898781', surface: '#ffffff', edge: '#a8a7a0', edgeStrong: '#52514e', label: '#4d4d4d', strong: '#0b0b0b', tooltip: '#ffffff', border: 'rgba(11,11,11,0.10)' },
		dark: { series: ['#3987e5', '#d95926', '#199e70'], themes: ['#3987e5', '#d95926', '#199e70', '#c98500', '#d55181', '#0ca30c', '#9085e9', '#e66767'],
			other: '#898781', surface: '#171717', edge: '#5f5e5a', edgeStrong: '#c3c2b7', label: '#e4e4e4', strong: '#f0efec', tooltip: '#262626', border: 'rgba(255,255,255,0.10)' }
	};
	// Knowledge types fold into three semantic families; colour follows the type, never its frequency.
	const families: Record<string, string> = { concept: 'concepts', method: 'methods', task: 'methods', dataset: 'data', material: 'data', metric: 'data' };
	const categoryLabels: Record<string, string> = { concepts: 'Concepts', methods: 'Methods & tasks', data: 'Data & measures', other: 'Other', led: 'Ours · Led', participated: 'Ours · Participated', paper: 'Papers', author: 'Authors', institution: 'Institutions' };
	const slots: Record<string, number> = { concepts: 0, methods: 1, data: 2, led: 0, paper: 0, author: 1, institution: 2 };
	const categoryOrder = ['concepts', 'methods', 'data', 'other', 'led', 'participated', 'paper', 'author', 'institution'];
	const typeLabels: Record<string, string> = { concept: 'Concept', method: 'Method', task: 'Task', dataset: 'Dataset', material: 'Material', metric: 'Metric', paper: 'Paper', author: 'Author', institution: 'Institution' };
	const edgeLabels: Record<string, string> = { authorship: 'Author', affiliation: 'Institution', citation: 'Reference' };
	const FONT = 'Inter, ui-sans-serif, system-ui, -apple-system, "Segoe UI", sans-serif';
	// One label size and one visibility threshold for the 2D and 3D views, both in screen pixels.
	const LABEL_SIZE = 11;
	const LABEL_THRESHOLD = 4.5;

	let data: LibraryGraphData | null = null;
	let indexStatus: LibraryGraphIndexStatus | undefined;
	let mode: Mode = 'knowledge';
	let colorBy: 'type' | 'theme' = 'type';
	let author = '';
	let error = '';
	let loading = true;
	let mounted = false;
	let dark = false;
	let chartElement: HTMLDivElement;
	let findInput: HTMLInputElement;
	let engine: Engine | undefined;
	let renderer: Sigma | undefined;
	let resize: ResizeObserver;
	let themeObserver: MutationObserver;
	let controller: AbortController;
	let indexController: AbortController;
	let selected: LibraryGraphNode | LibraryGraphEdge | null = null;
	let hidden = new Set<string>();
	let search = '';
	let opening = '';
	let layout: Layout | null = null;
	let layoutKey = '';
	let arranging = false;
	let hovered = '';
	let hoveredEdge = '';
	let hoveredTheme: number | null = null;
	let dragged = '';
	let placed: number[][] = [];
	let pinned: Set<string> | null = null;
	let tip: { x: number; y: number; text: string } | null = null;
	let activeTheme: number | null = null;
	let solid = false;
	let stage: HTMLDivElement;
	let labelCanvas: HTMLCanvasElement;
	let graph3d: ForceGraph3DInstance | undefined;
	let labelFrame = 0;
	let steered = false;
	const viewStates = new Map<Mode, ViewState>();
	let restoringView = false;
	let pendingNode: LibraryGraphNode | null = null;

	$: groupId = scope.group_id ?? '';
	$: accountId = $user?.id;
	$: sessionToken = $user?.token;
	$: scopeKey = JSON.stringify([accountId, paperIds, scope]);
	$: if (mounted) void load(sessionToken, JSON.stringify([scopeKey, revision]));
	$: if (mounted && data && sessionToken) void loadIndex(data, sessionToken, indexRevision);
	$: colors = dark ? palettes.dark : palettes.light;
	$: nodeById = new Map(data?.nodes.map(node => [node.id, node]) ?? []);
	$: edgeById = new Map(data?.edges.map(edge => [edge.id, edge]) ?? []);
	$: paperById = new Map(data?.papers.map(paper => [paper.id, paper]) ?? []);
	$: view = select(data, mode);
	$: degree = view.edges.reduce((counts, edge) => counts.set(edge.source, (counts.get(edge.source) ?? 0) + 1).set(edge.target, (counts.get(edge.target) ?? 0) + 1), new Map<string, number>());
	$: adjacency = view.edges.reduce((links, edge) => {
		for (const [from, to] of [[edge.source, edge.target], [edge.target, edge.source]]) {
			const entry = links.get(from) ?? links.set(from, { nodes: new Set(), edges: new Set() }).get(from)!;
			entry.nodes.add(to); entry.edges.add(edge.id);
		}
		return links;
	}, new Map<string, { nodes: Set<string>; edges: Set<string> }>());
	$: void arrange(view, degree);
	$: rendered = layout ? view.nodes.filter(node => !hidden.has(category(node)) && layout!.has(node.id)) : [];
	$: bylineNodes = mode === 'knowledge' ? select(data, 'authors').nodes.filter(node => node.kind === 'institution' || node.kind === 'author') : [];
	$: searchable = mode === 'knowledge' || mode === 'authors'
		? [...view.nodes.filter(node => !hidden.has(category(node))), ...bylineNodes] : rendered;
	$: legend = categoryOrder.map(key => ({ key, count: view.nodes.filter(node => category(node) === key).length })).filter(item => item.count);
	$: communities = data?.communities ?? [];
	$: themeColor = new Map(communities.slice(0, colors.themes.length).map((item, index) => [item.id, colors.themes[index]]));
	$: themed = mode === 'knowledge' && colorBy === 'theme' && communities.length > 0;
	$: ours = view.nodes.some(node => node.kind === 'paper' && node.role);
	// The group's own papers keep the primary hue; once they are present, outside papers step back to neutral.
	$: colorOf = (key: string) => key === 'participated' ? mix(colors.series[0], colors.surface, .5) : key === 'paper' && ours ? colors.other
		: key in slots ? colors.series[slots[key]] : colors.other;
	$: paint = (node: LibraryGraphNode) => themed ? themeColor.get(node.community ?? -1) ?? colors.other : colorOf(category(node));
	$: query = search.trim().toLocaleLowerCase();
	$: matches = query ? searchable.filter(node => [nodeLabel(node), ...node.aliases ?? []].some(text => text.toLocaleLowerCase().includes(query))).slice(0, 8) : [];
	$: aliasMatch = (node: LibraryGraphNode) => nodeLabel(node).toLocaleLowerCase().includes(query) ? '' : node.aliases?.find(alias => alias.toLocaleLowerCase().includes(query)) ?? '';
	$: if (engine) mount(view, layout);
	$: pin(focus, renderer);
	$: applySearchFocus(pendingNode, renderer);
	$: spotlit = spot(hovered, hoveredTheme, selected, pinned, activeTheme, matches.filter(node => layout?.has(node.id)), adjacency);
	$: if (renderer) repaint(spotlit, hoveredEdge, paint, hidden);
	$: if (graph3d) graph3d.graphData(scene(rendered));
	$: lit3d = selected ? spot('', null, selected, null, null, [], adjacency) : null;
	$: if (graph3d) graph3d.backgroundColor(colors.surface).linkColor(() => colors.edge).nodeColor(({ id }) => tint(paint, activeTheme, String(id), lit3d));
	$: authors = Array.from(new Map(data?.papers.flatMap(paper => paper.authors.map(item => [item.id, item] as const)) ?? []).values())
		.sort((a, b) => a.name.localeCompare(b.name));
	$: timeline = (data?.papers ?? []).filter(paper => !author || paper.authors.some(item => item.id === author))
		.sort((a, b) => (a.year ?? Infinity) - (b.year ?? Infinity) || a.title.localeCompare(b.title));
	$: selectedNode = selected && !('source' in selected) ? selected : null;
	$: selectedEdge = selected && 'source' in selected ? selected : null;
	$: neighbours = selectedNode ? view.edges.filter(edge => edge.source === selectedNode.id || edge.target === selectedNode.id)
		.map(edge => ({ edge, other: nodeById.get(edge.source === selectedNode.id ? edge.target : edge.source), outgoing: edge.source === selectedNode.id }))
		.filter(item => item.other).sort((a, b) => b.edge.weight - a.edge.weight).slice(0, 8) : [];
	$: proofs = [...selected?.evidence ?? [], ...selectedEdge?.sources ?? []];
	$: quotes = proofs.filter(proof => proof.quote);
	$: relatedPapers = (selectedNode?.paper_ids ?? []).map(id => paperById.get(id)).filter(paper => paper !== undefined);

	const link = (url: string) => originGroup ? `${url}${url.includes('?') ? '&' : '?'}group=${encodeURIComponent(originGroup)}` : url;
	const href = (target: Target) => target.share_id ? `/library?group=${encodeURIComponent(groupId)}` : link(target.viewer_url || target.url || '');
	const category = (node: LibraryGraphNode) => node.kind === 'knowledge' ? families[node.entity_type ?? 'concept'] ?? 'other' : node.kind === 'paper' && node.role ? node.role : node.kind;
	const typeOf = (node: LibraryGraphNode) => $i18n.t(typeLabels[node.kind === 'knowledge' ? node.entity_type ?? 'concept' : node.kind] ?? 'Other');
	const edgeText = (edge: LibraryGraphEdge) => edge.kind === 'co_citation' ? $i18n.t('Cited together by {{count}} papers', { count: edge.weight })
		: edge.label || $i18n.t(edgeLabels[edge.kind] ?? edge.kind);
	const clip = (text: string) => text.length > 30 ? `${text.slice(0, 29).trimEnd()}…` : text;
	function nodeLabel(node?: Pick<LibraryGraphNode, 'name' | 'name_detail'>, shorten = false) {
		if (!node) return '';
		const parts = node.name_detail ? [node.name, node.name_detail] : [node.name];
		return (shorten ? parts.map(clip) : parts).join(' · ');
	}
	/** Opaque blend toward the canvas: faded nodes never show edges through, and WebGL alpha stays out of the picture. */
	const mix = (color: string, base: string, amount: number) => `#${[1, 3, 5].map(at =>
		Math.round(parseInt(color.slice(at, at + 2), 16) * amount + parseInt(base.slice(at, at + 2), 16) * (1 - amount)).toString(16).padStart(2, '0')).join('')}`;

	async function loadEngine() {
		const [{ default: Sigma }, { default: Graph }, { createNodeBorderProgram }, { default: EdgeCurveProgram, createEdgeCurveProgram }] = await Promise.all([
			import('sigma'), import('graphology'), import('@sigma/node-border'), import('@sigma/edge-curve')]);
		return { Sigma, Graph,
			nodes: {
				ring: createNodeBorderProgram({ borders: [{ size: { value: .32 }, color: { attribute: 'color' } }, { size: { fill: true }, color: { attribute: 'core' } }] }),
				picked: createNodeBorderProgram({ borders: [{ size: { value: 2, mode: 'pixels' }, color: { attribute: 'ring' } }, { size: { value: 1.5, mode: 'pixels' }, color: { attribute: 'gap' } }, { size: { fill: true }, color: { attribute: 'color' } }] })
			},
			edges: { curve: EdgeCurveProgram, arrow: createEdgeCurveProgram({ arrowHead: { extremity: 'target', lengthToThicknessRatio: 5, widenessToThicknessRatio: 4 } }) } };
	}
	function select(graph: LibraryGraphData | null, current: Mode) {
		if (!graph || current === 'timeline') return { nodes: [] as LibraryGraphNode[], edges: [] as LibraryGraphEdge[] };
		let nodes = graph.nodes.filter(node => nodeKinds[current].includes(node.kind));
		const ids = new Set(nodes.map(node => node.id));
		const edges = graph.edges.filter(edge => edgeKinds[current].includes(edge.kind) && ids.has(edge.source) && ids.has(edge.target));
		// Bibliographic views only show papers that take part in a link; isolated works are listed in the timeline.
		if (current !== 'knowledge') {
			const linked = new Set(edges.flatMap(edge => [edge.source, edge.target]));
			nodes = nodes.filter(node => linked.has(node.id));
		}
		return { nodes, edges };
	}
	async function load(token: string | undefined, key: string) {
		indexController?.abort();
		controller?.abort(); const request = new AbortController(); controller = request;
		leave3d(); viewStates.clear(); restoringView = false; pendingNode = null;
		loading = Boolean(token); error = ''; selected = null; author = ''; search = ''; data = null; indexStatus = undefined; hidden = new Set(); activeTheme = null; hoveredTheme = null;
		if (!token) return;
		try {
			const cached = getCachedGraph<LibraryGraphData>(key);
			const result = cached ?? await getLibraryGraph(token, paperIds, scope, request.signal);
			if (request.signal.aborted) return;
			if (!cached) setCachedGraph(key, result);
			data = result;
		}
		catch (reason) { if (!request.signal.aborted) error = reason instanceof Error ? reason.message : String(reason); }
		finally { if (!request.signal.aborted) loading = false; }
	}
	async function loadIndex(graph: LibraryGraphData, token: string, _indexRevision: string) {
		indexController?.abort();
		indexStatus = graph.summary.semantic_index;
		if (!graph.summary.shown_papers || indexStatus?.status === 'ready') return;
		const request = new AbortController();
		indexController = request;
		try {
			const status = await getLibraryGraphIndexStatus(token, paperIds, scope, request.signal);
			if (request.signal.aborted) return;
			graph.summary.semantic_index = status;
			indexStatus = status;
		} catch { /* Coverage can be retried independently when the graph reopens. */ }
	}
	/** Radius in pixels, square-root of degree so hubs stand out without swallowing the map. */
	function sizeOf(node: LibraryGraphNode, max: number) {
		const share = Math.sqrt((degree.get(node.id) ?? 0) / Math.max(1, max));
		const low = node.kind === 'paper' ? 4.5 : 3;
		return Math.round((low + (14 - low) * share) * 10) / 10;
	}
	/** Positions come from a worker and are cached per scope, view and graph, so reopening draws at once. */
	async function arrange(current: typeof view, counts: typeof degree) {
		const max = Math.max(1, ...counts.values());
		const request = { nodes: current.nodes.map(node => ({ id: node.id, size: sizeOf(node, max) })),
			edges: current.edges.map(({ source, target, weight }) => ({ source, target, weight })) };
		const key = current.nodes.length ? `${scopeKey}|${mode}|${layoutSignature(request)}` : '';
		if (key === layoutKey) return;
		layoutKey = key;
		const result = key ? layoutGraph(key, request) : null;
		if (!(result instanceof Promise)) { layout = result; arranging = false; return; }
		layout = null; arranging = true;
		try { const done = await result; if (layoutKey === key) layout = done; }
		catch (reason) { if (layoutKey === key) error = reason instanceof Error ? reason.message : String(reason); }
		finally { if (layoutKey === key) arranging = false; }
	}
	function spot(node: string, theme: number | null, picked: typeof selected, held: typeof pinned, active: number | null, found: LibraryGraphNode[], links: typeof adjacency): Spotlight {
		const around = (id: string) => ({ nodes: new Set([id, ...links.get(id)?.nodes ?? []]), edges: links.get(id)?.edges ?? new Set<string>(), labels: (links.get(id)?.nodes.size ?? 0) <= 12 });
		const members = (id: number) => ({ nodes: new Set(view.nodes.filter(item => item.community === id).map(item => item.id)), labels: false });
		if (node) return around(node);
		if (theme !== null) return members(theme);
		if (picked && 'source' in picked) return { nodes: new Set([picked.source, picked.target]), edges: new Set([picked.id]), labels: true };
		if (picked) return around(picked.id);
		if (held) return { nodes: held, labels: held.size <= 12 };
		if (active !== null) return members(active);
		return found.length ? { nodes: new Set(found.map(item => item.id)), labels: true } : null;
	}
	/** Applies the host's focus to the drawn view: one match is selected, several are highlighted together, and the camera frames them. */
	function pin(target: typeof focus, current: typeof renderer) {
		pinned = null;
		if (!current) return;
		const restore = restoringView;
		restoringView = false;
		if (pendingNode) return;
		if (restore && selected) {
			frame('source' in selected ? [selected.source, selected.target] : [selected.id]);
			return;
		}
		if (restore && activeTheme !== null) {
			frame(view.nodes.filter(node => node.community === activeTheme).map(node => node.id));
			return;
		}
		if (!target) return;
		const names = new Set(target.entities?.map(name => name.toLocaleLowerCase()));
		const papers = new Set(target.paperIds);
		let ids = rendered.filter(node => [node.name, ...node.aliases ?? []].some(name => names.has(name.toLocaleLowerCase()))
			|| (target.community !== undefined && node.community === target.community) || (node.kind === 'paper' && node.paper_ids.some(id => papers.has(id)))).map(node => node.id);
		// Papers only reach the knowledge view through the entities they contributed.
		if (!ids.length && papers.size) ids = rendered.filter(node => node.paper_ids.some(id => papers.has(id))).map(node => node.id);
		if (ids.length === 1) selected = nodeById.get(ids[0]) ?? null;
		else if (ids.length) pinned = new Set(ids);
		frame(ids);
	}
	function analyzeNode(node: LibraryGraphNode) {
		const group = [node, ...[...adjacency.get(node.id)?.nodes ?? []].map(id => nodeById.get(id)).filter(item => item !== undefined)];
		onAnalyze?.({ entities: group.filter(item => item.kind === 'knowledge').map(item => item.name), paperIds: [...new Set(group.flatMap(item => item.paper_ids))],
			...(node.community !== undefined ? { community: node.community } : {}), label: node.name });
	}
	function analyzeTheme(id: number) {
		const theme = communities.find(item => item.id === id);
		if (theme) onAnalyze?.({ entities: view.nodes.filter(node => node.community === id).map(node => node.name), paperIds: theme.paper_ids, community: id, label: theme.label });
	}
	/** Labels claim their box in draw order; a later label that would collide is skipped. */
	const drawLabel: NodeLabelDrawingFunction = (context, node, settings) => {
		if (!node.label) return;
		const x = node.x + node.size + 4, y = node.y + settings.labelSize / 3;
		context.font = `${node.forceLabel ? 500 : 400} ${settings.labelSize}px ${settings.labelFont}`;
		const box = [x - 2, node.y - settings.labelSize * .7, x + context.measureText(node.label).width + 2, node.y + settings.labelSize * .7];
		if (placed.some(([left, top, right, bottom]) => box[0] < right && box[2] > left && box[1] < bottom && box[3] > top)) return;
		placed.push(box);
		context.lineJoin = 'round'; context.lineWidth = 3; context.strokeStyle = colors.surface;
		context.strokeText(node.label, x, y);
		context.fillStyle = colors.label; context.fillText(node.label, x, y);
	};
	const drawHover: NodeHoverDrawingFunction = (context, node, settings) => {
		const text = String((node as Attributes).name ?? node.label ?? '');
		if (!text) return;
		const size = settings.labelSize + 1, x = node.x + node.size + 6, height = size + 10;
		context.font = `500 ${size}px ${settings.labelFont}`;
		const width = context.measureText(text).width + 16;
		context.beginPath(); context.roundRect(x - 2, node.y - height / 2, width, height, 8);
		context.shadowColor = 'rgba(0,0,0,0.12)'; context.shadowBlur = 12; context.shadowOffsetY = 2;
		context.fillStyle = colors.tooltip; context.fill();
		context.shadowColor = 'transparent'; context.shadowBlur = 0; context.shadowOffsetY = 0;
		context.lineWidth = 1; context.strokeStyle = colors.border; context.stroke();
		context.fillStyle = colors.strong; context.fillText(text, x + 6, node.y + size / 3);
	};
	// Sigma runs reducers synchronously inside refresh, before later reactive statements settle, so they read `selected` directly.
	function nodeLook(id: string, attributes: Attributes) {
		const node = nodeById.get(id);
		const color = node ? paint(node) : colors.other;
		const look = { ...attributes, color, core: mix(color, colors.surface, .22), ring: colors.strong, gap: colors.surface };
		if (hidden.has(attributes.category)) return { ...look, hidden: true };
		if (selected && !('source' in selected) && selected.id === id) return { ...look, type: 'picked', size: attributes.size + 3, highlighted: true, zIndex: 3 };
		if (!spotlit || spotlit.nodes.has(id)) return { ...look, zIndex: spotlit ? 2 : 1, forceLabel: !!spotlit?.labels };
		return { ...look, color: mix(color, colors.surface, .14), core: mix(color, colors.surface, .05), label: null, zIndex: 0 };
	}
	function edgeLook(id: string, attributes: Attributes) {
		const look = { ...attributes, color: mix(colors.edge, colors.surface, attributes.alpha) };
		if (hidden.has(attributes.ends[0]) || hidden.has(attributes.ends[1])) return { ...look, hidden: true };
		if (id === hoveredEdge || (selected && 'source' in selected && selected.id === id)) return { ...look, color: colors.edgeStrong, size: attributes.size + 1, zIndex: 2 };
		if (!spotlit) return look;
		const near = spotlit.edges ? spotlit.edges.has(id) : spotlit.nodes.has(attributes.from) && spotlit.nodes.has(attributes.to);
		return near ? { ...look, color: mix(colors.edgeStrong, colors.surface, .7), zIndex: 1 } : { ...look, color: mix(colors.edge, colors.surface, .12), zIndex: 0 };
	}
	/** A new view replaces the renderer; colour, focus and filter changes only re-run the reducers and keep the camera. */
	function mount(current: typeof view, positions: Layout | null) {
		renderer?.kill(); renderer = undefined; hovered = ''; hoveredEdge = ''; tip = null; dragged = '';
		if (!engine || !positions || !current.nodes.length || !chartElement) return;
		const max = Math.max(1, ...degree.values());
		const weights = current.edges.map(edge => edge.weight);
		const [lightest, heaviest] = [Math.min(...weights), Math.max(...weights)];
		// Stretching x never brings two nodes closer, so a wide canvas fills without new overlaps.
		const stretch = Math.min(1.6, Math.max(1, chartElement.clientWidth / Math.max(1, chartElement.clientHeight)));
		// Radii shrink with the fit scale (to a floor), so discs that the layout kept apart stay apart on screen.
		const points = [...positions.values()];
		const span = (axis: 0 | 1) => Math.max(1, Math.max(...points.map(point => point[axis])) - Math.min(...points.map(point => point[axis])));
		const shrink = Math.min(1, Math.max(.45, Math.min((chartElement.clientWidth - 80) / (span(0) * stretch), (chartElement.clientHeight - 80) / span(1))));
		const graph = new engine.Graph({ multi: true, type: mode === 'citations' ? 'directed' : 'undirected' });
		for (const node of current.nodes) {
			const point = positions.get(node.id);
			if (point) graph.addNode(node.id, { x: point[0] * stretch, y: -point[1], size: sizeOf(node, max) * shrink, label: nodeLabel(node, true), name: nodeLabel(node),
				category: category(node), type: node.kind === 'paper' ? 'ring' : 'circle' });
		}
		const pairs = new Map<string, number>();
		for (const edge of current.edges) {
			if (edge.source === edge.target || graph.hasEdge(edge.id) || !graph.hasNode(edge.source) || !graph.hasNode(edge.target)) continue;
			const pair = [edge.source, edge.target].sort().join('\n');
			const index = pairs.get(pair) ?? 0;
			const share = heaviest > lightest ? Math.sqrt((edge.weight - lightest) / (heaviest - lightest)) : 0;
			pairs.set(pair, index + 1);
			graph.addEdgeWithKey(edge.id, edge.source, edge.target, { size: .5 + 2 * share, alpha: .4 + .35 * share, curvature: .14 + .12 * index,
				type: mode === 'citations' ? 'arrow' : 'curve', from: edge.source, to: edge.target, ends: [graph.getNodeAttribute(edge.source, 'category'), graph.getNodeAttribute(edge.target, 'category')] });
		}
		const instance = new engine.Sigma(graph, chartElement, {
			allowInvalidContainer: true, enableEdgeEvents: true, zIndex: true, hideEdgesOnMove: graph.size > 3000, stagePadding: 40,
			minCameraRatio: .05, maxCameraRatio: 2, nodeProgramClasses: engine.nodes, edgeProgramClasses: engine.edges, defaultEdgeType: 'curve',
			labelFont: FONT, labelSize: LABEL_SIZE, labelWeight: '400', labelColor: { color: colors.label },
			labelDensity: .6, labelGridCellSize: 110, labelRenderedSizeThreshold: LABEL_THRESHOLD,
			defaultDrawNodeLabel: drawLabel, defaultDrawNodeHover: drawHover, nodeReducer: nodeLook, edgeReducer: edgeLook
		});
		const pointer = (value: string) => { chartElement.style.cursor = value; };
		instance.on('beforeRender', () => { placed = []; });
		instance.on('enterNode', ({ node }) => { hovered = node; pointer('pointer'); });
		instance.on('leaveNode', () => { hovered = ''; pointer(''); });
		instance.on('enterEdge', ({ edge, event }) => {
			const item = edgeById.get(edge);
			hoveredEdge = edge; pointer('pointer');
			if (item) tip = { x: event.x, y: event.y, text: `${nodeLabel(nodeById.get(item.source))} ${mode === 'co_citations' || mode === 'authors' ? '—' : '→'} ${nodeLabel(nodeById.get(item.target))} · ${edgeText(item)}` };
		});
		instance.on('leaveEdge', () => { hoveredEdge = ''; tip = null; pointer(''); });
		instance.on('clickNode', ({ node }) => { selected = nodeById.get(node) ?? null; });
		instance.on('clickEdge', ({ edge }) => { selected = edgeById.get(edge) ?? null; });
		instance.on('clickStage', () => { selected = null; pinned = null; });
		instance.on('downNode', ({ node }) => { dragged = node; instance.setCustomBBox(instance.getBBox()); });
		instance.on('moveBody', ({ event, preventSigmaDefault }) => {
			if (!dragged) return;
			graph.mergeNodeAttributes(dragged, instance.viewportToGraph(event));
			preventSigmaDefault(); event.original.preventDefault(); event.original.stopPropagation();
		});
		instance.on('upNode', () => { dragged = ''; });
		instance.on('upStage', () => { dragged = ''; });
		renderer = instance;
	}
	function repaint(..._: unknown[]) {
		if (renderer?.getSetting('labelColor').color !== colors.label) renderer?.setSetting('labelColor', { color: colors.label });
		renderer?.scheduleRefresh();
	}
	const camera = () => renderer?.getCamera();
	function zoom(step: number) {
		if (step > 0) void camera()?.animatedZoom({ duration: 250 });
		else void camera()?.animatedUnzoom({ duration: 250 });
	}
	function fit() {
		if (graph3d) graph3d.zoomToFit(400);
		else void camera()?.animatedReset({ duration: 450 });
	}
	/** Moves the camera over the given nodes; the ratio grows with their spread so the group fills the canvas. */
	function frame(ids: string[]) {
		const points = ids.map(id => renderer?.getNodeDisplayData(id)).filter(point => point && !point.hidden) as { x: number; y: number }[];
		if (!points.length) return;
		const xs = points.map(point => point.x), ys = points.map(point => point.y);
		const spread = Math.max(Math.max(...xs) - Math.min(...xs), Math.max(...ys) - Math.min(...ys));
		const ratio = points.length === 1 ? Math.min(camera()!.ratio, .4) : Math.min(1, Math.max(.12, spread * 1.3));
		void camera()?.animate({ x: (Math.max(...xs) + Math.min(...xs)) / 2, y: (Math.max(...ys) + Math.min(...ys)) / 2, ratio }, { duration: 550, easing: 'cubicInOut' });
	}
	/** Highlights one theme and frames its nodes; a second click releases it. */
	function spotlight(id: number) {
		activeTheme = activeTheme === id ? null : id;
		if (graph3d) return;
		if (activeTheme === null) fit();
		else frame(view.nodes.filter(node => node.community === id).map(node => node.id));
	}
	function focusNode(node: LibraryGraphNode) {
		selected = node; search = '';
		if (graph3d) {
			const body = graph3d.graphData().nodes.find(item => item.id === node.id);
			if (body?.x === undefined) return;
			const ratio = 1 + 120 / (Math.hypot(body.x, body.y ?? 0, body.z ?? 0) || 1);
			graph3d.cameraPosition({ x: body.x * ratio, y: (body.y ?? 0) * ratio, z: (body.z ?? 0) * ratio }, body as { x: number; y: number; z: number }, 800);
			return;
		}
		frame([node.id]);
	}
	function selectResult(node: LibraryGraphNode) {
		if (mode === 'knowledge' && (node.kind === 'institution' || node.kind === 'author')) {
			setMode('authors');
			hidden = new Set([...hidden].filter(key => key !== node.kind));
		}
		search = '';
		pendingNode = node;
	}
	function applySearchFocus(node: typeof pendingNode, current: typeof renderer) {
		if (!node || !current?.getGraph().hasNode(node.id)) return;
		pendingNode = null;
		pinned = null;
		focusNode(node);
	}
	function choose(next: LibraryGraphNode | LibraryGraphEdge | null) {
		selected = next;
		if (next && !('source' in next) && rendered.some(node => node.id === next.id)) focusNode(next);
	}
	function keydown(event: KeyboardEvent) {
		const keys: Record<string, () => void> = { Escape: () => { pendingNode = null; selected = null; pinned = null; activeTheme = null; }, '/': () => findInput?.focus(), '+': () => zoom(1), '=': () => zoom(1), '-': () => zoom(-1), '0': fit };
		if (!keys[event.key] || event.metaKey || event.ctrlKey || event.altKey) return;
		event.preventDefault(); keys[event.key]();
	}
	function toggle(key: string) {
		hidden = new Set(hidden.has(key) ? [...hidden].filter(item => item !== key) : [...hidden, key]);
		if (selectedNode && hidden.has(category(selectedNode))) selected = null;
		if (pendingNode && hidden.has(category(pendingNode))) pendingNode = null;
	}
	function setMode(next: Mode) {
		if (mode === next) return;
		leave3d();
		viewStates.set(mode, { selected, hidden, activeTheme });
		const previous = viewStates.get(next);
		mode = next; search = ''; hoveredTheme = null; pendingNode = null;
		selected = previous?.selected ?? null; hidden = previous?.hidden ?? new Set(); activeTheme = previous?.activeTheme ?? null;
		restoringView = Boolean(previous);
	}
	function setColorBy(next: typeof colorBy) {
		colorBy = next; activeTheme = null; hoveredTheme = null;
		if (hidden.size) hidden = new Set();
	}
	const tint = (color: typeof paint, theme: number | null, id: string, lit: Spotlight = null) => {
		const node = nodeById.get(id);
		if (!node) return colors.other;
		if (lit && !lit.nodes.has(id)) return mix(color(node), colors.surface, .14);
		return theme !== null && node.community !== theme ? `${color(node)}33` : color(node);
	};
	function scene(nodes: LibraryGraphNode[]) {
		const ids = new Set(nodes.map(node => node.id));
		const max = Math.max(1, ...degree.values());
		return { nodes: nodes.map(node => ({ id: node.id, size: sizeOf(node, max) })),
			links: view.edges.filter(edge => ids.has(edge.source) && ids.has(edge.target)).map(({ source, target }) => ({ source, target })) };
	}
	async function enter3d() {
		const canvas = document.createElement('canvas');
		if (!(canvas.getContext('webgl2') ?? canvas.getContext('webgl'))) { toast.info($i18n.t('3D needs WebGL, which this browser has turned off. Showing the graph in 2D.')); return; }
		solid = true; activeTheme = null; hovered = ''; tip = null;
		try {
			const { default: ForceGraph3D } = await import('3d-force-graph');
			await tick();
			if (!solid || !stage || graph3d) return;
			const { Vector3 } = await import('three');
			// Sphere radius is the node's 2D radius: the library draws cbrt(value) × relative size.
			const instance = new ForceGraph3D(stage, { controlType: 'orbit' })
				.width(stage.clientWidth).height(stage.clientHeight).showNavInfo(false).cooldownTicks(200)
				.nodeRelSize(1).nodeVal(node => (node as { size: number }).size ** 3).nodeOpacity(.95).linkOpacity(.35)
				.nodeLabel(() => '')
				.onNodeHover(node => { hovered = node ? String(node.id) : ''; stage.style.cursor = node ? 'pointer' : ''; })
				.onNodeClick(({ id }) => { selected = nodeById.get(String(id)) ?? null; })
				.onBackgroundClick(() => { selected = null; });
			// Repulsion reaches four link lengths: unlinked nodes stay beside the linked body instead of drifting out of sight.
			(instance.d3Force('charge') as unknown as { distanceMax(value: number): void }).distanceMax(120);
			// The whole graph stays in frame while it settles, until the reader takes the camera.
			let ticks = 0;
			steered = false;
			(instance.controls() as { addEventListener(type: string, listener: () => void): void }).addEventListener('start', () => { steered = true; });
			instance.onEngineTick(() => { if (!steered && ++ticks % 20 === 0) instance.zoomToFit(0); })
				.onEngineStop(() => { if (!steered) instance.zoomToFit(400); });
			const point = new Vector3();
			/** Labels reuse the 2D drawing: screen-pixel text beside the node, larger nodes first, collisions skipped. */
			const drawLabels = () => {
				labelFrame = requestAnimationFrame(drawLabels);
				if (!labelCanvas || !stage) return;
				const [width, height, scale] = [stage.clientWidth, stage.clientHeight, window.devicePixelRatio || 1];
				if (labelCanvas.width !== Math.round(width * scale) || labelCanvas.height !== Math.round(height * scale)) {
					labelCanvas.width = Math.round(width * scale); labelCanvas.height = Math.round(height * scale);
				}
				const lens = instance.camera() as unknown as { fov: number; aspect: number; matrixWorldInverse: { elements: number[] }; updateProjectionMatrix(): void };
				// The lens's 50° covers the longer side, so spheres near the edge of a wide canvas stay round.
				const fov = lens.aspect > 1 ? 2 * Math.atan(Math.tan(25 * Math.PI / 180) / lens.aspect) * 180 / Math.PI : 50;
				if (Math.abs(lens.fov - fov) > .01) { lens.fov = fov; lens.updateProjectionMatrix(); }
				const context = labelCanvas.getContext('2d')!;
				context.setTransform(scale, 0, 0, scale, 0, 0);
				context.clearRect(0, 0, width, height);
				placed = [];
				const focal = height / 2 / Math.tan(lens.fov * Math.PI / 360);
				const shown: Array<{ id: string; x: number; y: number; size: number; forced: boolean }> = [];
				for (const body of instance.graphData().nodes as Array<{ id: string; size: number; x?: number; y?: number; z?: number }>) {
					// Hovering names one node; only a selection dims the rest, so only a selection hides their labels.
					const forced = body.id === hovered || (lit3d !== null && lit3d.nodes.has(body.id) && (lit3d.labels || body.id === selectedNode?.id));
					if (body.x === undefined || (lit3d && !forced && !lit3d.nodes.has(body.id))) continue;
					const depth = -point.set(body.x, body.y ?? 0, body.z ?? 0).applyMatrix4(lens.matrixWorldInverse as never).z;
					if (depth <= 0) continue;
					const size = body.size * focal / depth;
					if (!forced && size < LABEL_THRESHOLD) continue;
					const x = width / 2 + point.x * focal / depth, y = height / 2 - point.y * focal / depth;
					if (x < -200 || x > width || y < 0 || y > height) continue;
					shown.push({ id: body.id, x, y, size, forced });
				}
				shown.sort((a, b) => Number(b.forced) - Number(a.forced) || b.size - a.size);
				for (const item of shown) {
					drawLabel(context, { ...item, key: item.id, label: nodeLabel(nodeById.get(item.id), true), forceLabel: item.forced } as unknown as Parameters<NodeLabelDrawingFunction>[1],
						{ labelSize: LABEL_SIZE, labelFont: FONT } as Parameters<NodeLabelDrawingFunction>[2]);
				}
			};
			graph3d = instance;
			labelFrame = requestAnimationFrame(drawLabels);
		} catch (reason) { leave3d(); toast.error(reason instanceof Error ? reason.message : String(reason)); }
	}
	function leave3d() {
		solid = false;
		cancelAnimationFrame(labelFrame);
		if (!graph3d) return;
		graph3d.renderer().forceContextLoss(); graph3d._destructor(); graph3d = undefined;
	}
	/** Group papers open through their share, which creates or reuses the reader's private reading entry. */
	async function open(event: MouseEvent, target: Target) {
		if (!target.share_id || event.metaKey || event.ctrlKey) return;
		event.preventDefault();
		if (opening) return;
		opening = target.share_id;
		try {
			const paper = await openGroupShare(localStorage.token, target.share_id);
			const params = new URLSearchParams({ group: groupId, share: target.share_id, ...(target.page ? { page: String(target.page) } : {}) });
			await goto(`/library/papers/${encodeURIComponent(paper.id)}?${params}`);
		} catch (reason) { toast.error(reason instanceof Error ? reason.message : String(reason)); }
		finally { opening = ''; }
	}
	onMount(() => {
		mounted = true;
		dark = document.documentElement.classList.contains('dark');
		themeObserver = new MutationObserver(() => { dark = document.documentElement.classList.contains('dark'); });
		themeObserver.observe(document.documentElement, { attributes: true, attributeFilter: ['class'] });
		resize = new ResizeObserver(() => {
			renderer?.resize(); renderer?.scheduleRefresh();
			graph3d?.width(chartElement.clientWidth).height(chartElement.clientHeight);
		});
		resize.observe(chartElement);
		loadEngine().then(async loaded => { await tick(); if (mounted) engine = loaded; }).catch(reason => error = String(reason));
	});
	onDestroy(() => { mounted = false; controller?.abort(); indexController?.abort(); resize?.disconnect(); themeObserver?.disconnect(); leave3d(); renderer?.kill(); });
</script>


<section class="@container space-y-3 p-4 text-sm">
	<div class="flex flex-wrap items-center gap-x-4 gap-y-2">
		<SegmentedControl>{#each Object.entries(modes) as [value, label]}<button aria-pressed={mode === value} on:click={() => setMode(value as Mode)}>{$i18n.t(label)}</button>{/each}</SegmentedControl>
		{#if data}<dl class="flex flex-wrap items-center gap-1.5 text-xs">
			<div class="flex items-baseline gap-1.5 rounded-lg bg-gray-50 px-2.5 py-1 dark:bg-gray-850"><dt class="text-gray-500">{$i18n.t('Papers')}</dt><dd class="font-medium tabular-nums text-gray-900 dark:text-gray-100">{data.summary.shown_papers}{#if data.summary.shown_papers < data.summary.total_papers}<span class="text-gray-400">/{data.summary.total_papers}</span>{/if}</dd></div>
			<div class="flex items-baseline gap-1.5 rounded-lg bg-gray-50 px-2.5 py-1 dark:bg-gray-850"><dt class="text-gray-500">{$i18n.t('Knowledge graph')}</dt><dd class="font-medium tabular-nums text-gray-900 dark:text-gray-100">{data.summary.graph_papers}<span class="text-gray-400">/{data.summary.shown_papers}</span></dd></div>
			{#if indexStatus}<div class="flex items-baseline gap-1.5 rounded-lg bg-gray-50 px-2.5 py-1 dark:bg-gray-850"><dt class="text-gray-500">{$i18n.t('Semantic index')}</dt><dd class="font-medium tabular-nums text-gray-900 dark:text-gray-100">{indexStatus.indexed_blocks.toLocaleString()}<span class="text-gray-400">/{indexStatus.total_blocks.toLocaleString()}</span></dd></div>{/if}
		</dl>{/if}
	</div>
	{#if error}<p role="alert" class="text-xs text-red-500">{error}</p>{/if}

	<div class="grid gap-3 @3xl:grid-cols-[minmax(0,1fr)_17rem]" class:hidden={mode === 'timeline'}>
		<div class="min-w-0 space-y-2">
			<div class="flex min-h-8 flex-wrap items-center gap-2">
				{#if mode === 'knowledge' && communities.length}<div class="flex items-center gap-1.5 text-xs text-gray-500">{$i18n.t('Color by')}
					<SegmentedControl><button aria-pressed={colorBy === 'type'} on:click={() => setColorBy('type')}>{$i18n.t('Type')}</button><button aria-pressed={colorBy === 'theme'} on:click={() => setColorBy('theme')}>{$i18n.t('Theme')}</button></SegmentedControl>
				</div>{/if}
				{#if legend.length > 1 && !themed}<div class="flex flex-wrap items-center gap-1" role="group" aria-label={$i18n.t('Categories')}>
					{#each legend as item (item.key)}
						<button type="button" aria-pressed={!hidden.has(item.key)} class="inline-flex items-center gap-1.5 rounded-lg px-2 py-1 text-xs text-gray-700 transition hover:bg-gray-50 aria-[pressed=false]:text-gray-400 dark:text-gray-300 dark:hover:bg-gray-850 dark:aria-[pressed=false]:text-gray-600" on:click={() => toggle(item.key)}>
							<span class="size-2.5 shrink-0 rounded-full border-[1.5px]"
								style="border-color: {colorOf(item.key)}; background: {hidden.has(item.key) ? 'transparent' : ['paper', 'led', 'participated'].includes(item.key) ? mix(colorOf(item.key), colors.surface, .22) : colorOf(item.key)}"></span>
							{$i18n.t(categoryLabels[item.key])}<span class="tabular-nums text-gray-400">{item.count}</span>
						</button>
					{/each}
				</div>{/if}
				<div class="relative ml-auto flex items-center gap-1">
					<form class="flex w-52 items-center gap-2 rounded-xl bg-gray-50 px-2.5 dark:bg-gray-850" on:submit|preventDefault={() => matches[0] && selectResult(matches[0])}>
						<Search className="size-3.5 shrink-0 text-gray-400" />
						<input bind:this={findInput} class="min-w-0 flex-1 bg-transparent py-1.5 text-xs outline-none" bind:value={search} on:keydown={event => event.key === 'Escape' && (search = '')} placeholder={$i18n.t('Find in graph')} aria-label={$i18n.t('Find in graph')} disabled={!searchable.length} />
						{#if search}<button type="button" class="rounded p-0.5 text-gray-400 hover:text-gray-600" aria-label={$i18n.t('Clear')} on:click={() => search = ''}><X className="size-3" /></button>{/if}
					</form>
					{#if search.trim()}<div class="absolute top-full right-8 z-10 mt-1 w-64 overflow-hidden rounded-xl border border-gray-100 bg-white py-1 shadow-lg dark:border-gray-800 dark:bg-gray-900">
						{#each matches as node (node.id)}
							<button type="button" class="flex w-full items-center gap-2 px-3 py-1.5 text-left text-xs hover:bg-gray-50 dark:hover:bg-gray-850" on:click={() => selectResult(node)}>
								<span class="size-2 shrink-0 rounded-full" style="background: {paint(node)}"></span>
								<span class="min-w-0 flex-1 truncate" title={nodeLabel(node)}>{nodeLabel(node)}{#if aliasMatch(node)}<span class="text-gray-400"> · {aliasMatch(node)}</span>{/if}</span><span class="shrink-0 text-gray-400">{typeOf(node)}</span>
							</button>
						{:else}<p class="px-3 py-1.5 text-xs text-gray-500">{$i18n.t('No results found')}</p>{/each}
					</div>{/if}
					{#if allow3d && mode === 'knowledge'}<Tooltip content={$i18n.t('3D view')}><button type="button" class="rounded-lg p-1.5 text-gray-500 hover:bg-gray-50 disabled:opacity-40 aria-pressed:bg-gray-100 aria-pressed:text-gray-900 dark:hover:bg-gray-850 dark:aria-pressed:bg-gray-800 dark:aria-pressed:text-gray-100" aria-label={$i18n.t('3D view')} aria-pressed={solid} disabled={!rendered.length} on:click={() => solid ? leave3d() : enter3d()}><Cube className="size-3.5" /></button></Tooltip>{/if}
				</div>
			</div>
			<div class="relative overflow-hidden rounded-xl border border-gray-100 dark:border-gray-800" style="background: {colors.surface}">
				<!-- svelte-ignore a11y_no_noninteractive_tabindex a11y_no_noninteractive_element_interactions -->
				<div bind:this={chartElement} class="h-[min(58vh,560px)] min-h-[320px] w-full outline-none" role="application" tabindex="0" aria-label={$i18n.t('Graph')} on:keydown={keydown}></div>
				{#if solid}<div bind:this={stage} class="absolute inset-0" style="background: {colors.surface}" aria-label={$i18n.t('3D view')}></div>
				<canvas bind:this={labelCanvas} class="pointer-events-none absolute inset-0 size-full" aria-hidden="true"></canvas>{/if}
				{#if tip}<div class="pointer-events-none absolute z-10 max-w-72 rounded-lg border border-gray-100 bg-white px-2.5 py-1.5 text-xs text-gray-800 shadow-sm dark:border-gray-800 dark:bg-gray-850 dark:text-gray-100" style="left: {Math.max(4, Math.min(tip.x + 12, chartElement.clientWidth - 292))}px; top: {tip.y + 14}px">{tip.text}</div>{/if}
				{#if rendered.length}<div class="absolute right-3 bottom-3 flex flex-col overflow-hidden rounded-xl border border-gray-100 bg-white/80 text-gray-600 shadow-sm backdrop-blur dark:border-gray-800 dark:bg-gray-900/80 dark:text-gray-300">
					{#if !solid}<button type="button" class="p-1.5 hover:bg-gray-100 dark:hover:bg-gray-800" aria-label={$i18n.t('Zoom in')} on:click={() => zoom(1)}><Plus className="size-3.5" strokeWidth="1.75" /></button>
					<button type="button" class="p-1.5 hover:bg-gray-100 dark:hover:bg-gray-800" aria-label={$i18n.t('Zoom out')} on:click={() => zoom(-1)}><Minus className="size-3.5" strokeWidth="1.75" /></button>{/if}
					<button type="button" class="p-1.5 hover:bg-gray-100 dark:hover:bg-gray-800" aria-label={$i18n.t('Reset view')} on:click={fit}><ArrowsPointingOut className="size-3.5" /></button>
				</div>{/if}
				{#if loading || arranging || (solid && !graph3d)}<div class="pointer-events-none absolute inset-0 flex items-center justify-center"><Spinner className="size-5" /></div>
				{:else if data && !view.nodes.length}
					<div class="pointer-events-none absolute inset-0 flex items-center justify-center p-8">
						<p class="max-w-sm text-center text-xs leading-relaxed text-gray-500">
							{#if mode === 'co_citations'}{$i18n.t('No co-citations in these papers')}
							{:else if mode === 'citations'}{$i18n.t('No citations between these papers')}
							{:else if mode === 'authors'}{$i18n.t('No authors recorded for these papers. Refresh their bibliography to add authors.')}
							{:else if groupId}{$i18n.t('No shared knowledge graph yet. Papers join this map when they are shared after AI guide has run.')}
							{:else}{$i18n.t('No saved relationships in this scope. Run AI guide on a paper to prepare its evidence.')}{/if}
						</p>
					</div>{/if}
			</div>
		</div>

		{#if selected}
			<aside class="min-w-0 space-y-3 rounded-xl border border-gray-100 p-3 dark:border-gray-800 @3xl:max-h-[calc(min(58vh,560px)+2.75rem)] @3xl:overflow-y-auto">
				<div class="flex items-start gap-2">
					{#if selectedNode}<span class="mt-1.5 size-2.5 shrink-0 rounded-full" style="background: {paint(selectedNode)}"></span>{/if}
					<div class="min-w-0 flex-1">
						{#if selectedNode}
							<h3 class="font-medium leading-snug break-words">{nodeLabel(selectedNode)}</h3>
							<p class="mt-0.5 text-xs text-gray-500">{typeOf(selectedNode)}{#if selectedNode.role} · {$i18n.t(categoryLabels[selectedNode.role])}{/if} · {$i18n.t('{{count}} connections', { count: degree.get(selectedNode.id) ?? 0 })}</p>
							{#if selectedNode.aliases?.length}<p class="mt-1 text-xs leading-relaxed break-words text-gray-700 dark:text-gray-300"><span class="text-gray-500">{$i18n.t('Also known as')}</span> {selectedNode.aliases.join(' · ')}</p>{/if}
						{:else if selectedEdge}
							<h3 class="font-medium leading-snug break-words">{nodeLabel(nodeById.get(selectedEdge.source))} <span class="text-gray-400">→</span> {nodeLabel(nodeById.get(selectedEdge.target))}</h3>
							<p class="mt-0.5 text-xs text-gray-500">{edgeText(selectedEdge)}</p>
						{/if}
					</div>
					<button type="button" class="rounded-lg p-1 text-gray-400 hover:bg-gray-50 hover:text-gray-600 dark:hover:bg-gray-850" aria-label={$i18n.t('Close')} on:click={() => selected = null}><X className="size-3.5" /></button>
				</div>
				<div class="flex flex-wrap gap-1.5 empty:hidden">
					{#if selectedNode?.kind === 'author'}<button type="button" class="rounded-lg bg-gray-50 px-2 py-1 text-xs hover:bg-gray-100 dark:bg-gray-850 dark:hover:bg-gray-800" on:click={() => { author = selectedNode?.id ?? ''; setMode('timeline'); }}>{$i18n.t('Publication timeline')}</button>{/if}
					{#if selectedNode?.kind === 'paper' && paperById.get(selectedNode.paper_ids[0])}{@const paper = paperById.get(selectedNode.paper_ids[0])}
						<a href={href(paper ?? {})} on:click={event => open(event, paper ?? {})} class="rounded-lg bg-gray-50 px-2 py-1 text-xs hover:bg-gray-100 dark:bg-gray-850 dark:hover:bg-gray-800">{$i18n.t('Open paper')}</a>{/if}
					{#if onAnalyze && selectedNode}<button type="button" class="rounded-lg bg-gray-50 px-2 py-1 text-xs hover:bg-gray-100 dark:bg-gray-850 dark:hover:bg-gray-800" on:click={() => selectedNode && analyzeNode(selectedNode)}>{$i18n.t('Analyze this')}</button>{/if}
					{#if onAsk && quotes.length}<button type="button" class="rounded-lg bg-gray-50 px-2 py-1 text-xs hover:bg-gray-100 dark:bg-gray-850 dark:hover:bg-gray-800" on:click={() => onAsk?.(quotes.map(proof => proof.quote).join('\n\n'), quotes[0].page)}>{$i18n.t('Q&A')}</button>{/if}
				</div>
				{#if proofs.length}<div class="space-y-1">
					<h4 class="text-xs font-medium text-gray-500">{$i18n.t('Evidence')}</h4>
					{#each proofs as proof}{#if proof.quote}<a href={href(proof)} on:click={event => open(event, proof)} class="block rounded-lg border-l-2 border-gray-200 py-1 pr-1 pl-2.5 text-xs hover:bg-gray-50 dark:border-gray-700 dark:hover:bg-gray-850">
						<p class="leading-relaxed text-gray-800 dark:text-gray-200">{proof.quote}</p>
						<p class="mt-1 truncate text-gray-500">{proof.title}{#if proof.page} · {$i18n.t('Reading page {{number}}', { number: proof.page })}{/if}</p>
					</a>{:else}<a href={href(proof)} on:click={event => open(event, proof)} class="block truncate rounded-lg px-2 py-1 text-xs hover:bg-gray-50 dark:hover:bg-gray-850">{proof.title}{#if proof.page}<span class="text-gray-500"> · {$i18n.t('Reading page {{number}}', { number: proof.page })}</span>{/if}</a>{/if}{/each}
				</div>{/if}
				{#if neighbours.length}<div class="space-y-0.5">
					<h4 class="text-xs font-medium text-gray-500">{$i18n.t('Relationships')}</h4>
					{#each neighbours as item (item.edge.id)}
						<button type="button" class="flex w-full items-center gap-2 rounded-lg px-2 py-1 text-left text-xs hover:bg-gray-50 dark:hover:bg-gray-850" on:click={() => choose(item.other ?? null)}>
							<span class="size-2 shrink-0 rounded-full" style="background: {item.other ? paint(item.other) : colors.other}"></span>
							<span class="min-w-0 flex-1 truncate">{nodeLabel(item.other)}</span>
							<span class="max-w-[45%] shrink-0 truncate text-gray-400">{item.outgoing ? '' : '← '}{edgeText(item.edge)}</span>
						</button>
					{/each}
				</div>{/if}
				{#if relatedPapers.length && !(selectedNode?.kind === 'paper')}<div class="space-y-0.5">
					<h4 class="text-xs font-medium text-gray-500">{$i18n.t('Papers')}</h4>
					{#each relatedPapers as paper (paper.id)}<a href={href(paper)} on:click={event => open(event, paper)} class="block truncate rounded-lg px-2 py-1 text-xs hover:bg-gray-50 dark:hover:bg-gray-850">{paper.title}</a>{/each}
				</div>{/if}
			</aside>
		{:else if themed}
			<div class="min-w-0 rounded-xl border border-gray-100 p-2 dark:border-gray-800 @3xl:max-h-[calc(min(58vh,560px)+2.75rem)] @3xl:overflow-y-auto" role="group" aria-label={$i18n.t('Themes')}>
				<div class="grid grid-cols-[minmax(0,1fr)_2.75rem_2.75rem] gap-2 px-2 pt-1 pb-1.5 text-xs font-medium text-gray-500"><span>{$i18n.t('Themes')}</span><span class="text-right">{$i18n.t('Nodes')}</span><span class="text-right">{$i18n.t('Papers')}</span></div>
				{#each communities as item (item.id)}
					<button type="button" aria-pressed={activeTheme === item.id} class="grid w-full grid-cols-[minmax(0,1fr)_2.75rem_2.75rem] items-center gap-2 rounded-lg px-2 py-1 text-left text-xs hover:bg-gray-50 aria-pressed:bg-gray-100 dark:hover:bg-gray-850 dark:aria-pressed:bg-gray-800" on:click={() => spotlight(item.id)} on:mouseenter={() => hoveredTheme = item.id} on:mouseleave={() => hoveredTheme = null} on:focus={() => hoveredTheme = item.id} on:blur={() => hoveredTheme = null}>
						<span class="flex min-w-0 items-center gap-2"><span class="size-2 shrink-0 rounded-full" style="background: {themeColor.get(item.id) ?? colors.other}"></span><span class="truncate">{item.label}</span></span>
						<span class="text-right tabular-nums text-gray-500">{item.size}</span><span class="text-right tabular-nums text-gray-500">{item.paper_ids.length}</span>
					</button>
					{#if onAnalyze && activeTheme === item.id}<button type="button" class="my-1 ml-6 rounded-lg bg-gray-50 px-2 py-1 text-xs hover:bg-gray-100 dark:bg-gray-850 dark:hover:bg-gray-800" on:click={() => analyzeTheme(item.id)}>{$i18n.t('Analyze this')}</button>{/if}
				{/each}
			</div>
		{:else if rendered.length}
			<p class="hidden items-center justify-center rounded-xl border border-dashed border-gray-100 p-6 text-center text-xs leading-relaxed text-gray-400 dark:border-gray-800 @3xl:flex">{$i18n.t('Select a node or link to see its evidence and connections.')}</p>
		{/if}
	</div>

	{#if mode === 'timeline'}
		<div class="w-64"><Selector bind:value={author} items={[{value:'', label:$i18n.t('All authors')}, ...authors.map(item => ({value:item.id, label:nodeLabel(nodeById.get(item.id) ?? item)}))]} placeholder={$i18n.t('All authors')} ariaLabel={$i18n.t('Authors')} /></div>
		<div class="h-[min(58vh,560px)] min-h-[320px] overflow-y-auto [scrollbar-gutter:stable]">
		{#if loading}<div class="flex h-full items-center justify-center"><Spinner className="size-5" /></div>{:else}
		<ol class="divide-y divide-gray-100 dark:divide-gray-850">
			{#each timeline as work (work.id)}
				<li class="grid grid-cols-[3rem_minmax(0,1fr)] gap-2 py-3">
					<span class="text-xs tabular-nums text-gray-500">{work.year ?? '–'}</span>
					<div class="min-w-0 space-y-1">
						<a class="font-medium hover:underline" href={href(work)} on:click={event => open(event, work)}>{work.title}</a>
						<p class="text-xs text-gray-500">{[work.authors.map(item => item.name).join(', '), work.venue].filter(Boolean).join(' · ')}</p>
						{#if work.keywords.length}<p class="text-xs text-gray-500">{work.keywords.join(' · ')}</p>{/if}
						{#if work.related.length}<details class="text-xs">
							<summary class="cursor-pointer text-gray-500">{$i18n.t('Papers with shared references')} ({work.related.length})</summary>
							{#each work.related as related}{@const peer = paperById.get(related.paper_id)}
								{#if peer}<a href={href(peer)} on:click={event => open(event, peer)} class="mt-1 block hover:underline">{peer.title} · {$i18n.t('{{count}} shared references', {count:related.shared_references})}</a>{/if}
							{/each}
						</details>{/if}
					</div>
				</li>
			{:else}<li class="py-3 text-xs text-gray-500">{$i18n.t('No results found')}</li>{/each}
		</ol>{/if}
		</div>
	{/if}
	{#if data && !groupId && mode === 'knowledge' && data.summary.graph_papers < data.summary.shown_papers}<div class="space-y-1 border-t border-gray-100 pt-3 text-xs dark:border-gray-800"><span class="text-gray-500">{$i18n.t('No saved knowledge graph')}</span>{#each data.papers.filter(paper => !paper.graph_ready).slice(0, 8) as paper}<a href={link(`${paper.url}?panel=guide`)} class="block truncate py-1 hover:underline">{paper.title}</a>{/each}</div>{/if}
</section>
