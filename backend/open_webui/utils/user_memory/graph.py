"""Query-local navigation over one user's SPO triples.

Ported from graph-memory (src/graph/community.ts, src/graph/pagerank.ts and
the navigation helpers in src/store/store.ts): subject/object terms are
nodes, each triple is an undirected edge, Label Propagation narrows the
candidate scope and Personalized PageRank ranks terms for the current query.
The graph is rebuilt per call from the caller's rows, so no cache can mix two
users' graphs.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from open_webui.utils.user_memory.text import normalize_term

PAGERANK_DAMPING = 0.85
PAGERANK_ITERATIONS = 20
MIN_SEED_CHARS = 2


@dataclass
class NavigationGraph:
    adj: dict[str, list[str]] = field(default_factory=dict)
    # memory id -> list of (subject term, object term)
    memory_edges: dict[str, list[tuple[str, str]]] = field(default_factory=dict)


def build_graph(memories: list[dict]) -> NavigationGraph:
    graph = NavigationGraph()
    for memory in memories:
        memory_id = str(memory["id"])
        for triple in memory.get("triples") or []:
            if not isinstance(triple, dict):
                continue
            subject = normalize_term(triple.get("subject", ""))
            obj = normalize_term(triple.get("object", ""))
            if not subject or not obj:
                continue
            graph.adj.setdefault(subject, [])
            graph.adj.setdefault(obj, [])
            if subject != obj:
                # Repeated evidence intentionally adds another edge occurrence.
                graph.adj[subject].append(obj)
                graph.adj[obj].append(subject)
            graph.memory_edges.setdefault(memory_id, []).append((subject, obj))
    return graph


def propagate_labels(graph: NavigationGraph) -> dict[str, str]:
    """Deterministic Label Propagation (ties -> lexicographically smallest)."""
    nodes = sorted(graph.adj)
    label = {node: node for node in nodes}
    for _ in range(len(nodes)):
        changed = False
        for node in nodes:
            neighbors = graph.adj[node]
            if not neighbors:
                continue
            freq: dict[str, int] = {}
            for neighbor in neighbors:
                freq[label[neighbor]] = freq.get(label[neighbor], 0) + 1
            best, best_count = label[node], 0
            for candidate, count in freq.items():
                if count > best_count or (count == best_count and candidate < best):
                    best, best_count = candidate, count
            if label[node] != best:
                label[node] = best
                changed = True
        if not changed:
            break
    return label


def find_seeds(graph: NavigationGraph, query: str) -> list[str]:
    """Stored terms literally present in the query, most specific phrase wins."""
    normalized = normalize_term(query)
    if not normalized:
        return []
    matches = [
        term for term in graph.adj
        if len(term) >= MIN_SEED_CHARS and term in normalized
    ]
    return sorted(
        term for term in matches
        if not any(other != term and len(other) > len(term) and term in other for other in matches)
    )


def personalized_pagerank(graph: NavigationGraph, seeds: list[str] | dict[str, float],
                          candidates: set[str]) -> dict[str, float]:
    """Seeds teleport uniformly, or in proportion to their weights when given as a mapping."""
    weights = seeds if isinstance(seeds, dict) else dict.fromkeys(seeds, 1.0)
    valid = [seed for seed, weight in weights.items() if seed in graph.adj and weight > 0]
    if not valid:
        return {}
    nodes = [node for node in graph.adj if node in candidates]
    node_set = set(nodes)
    total = sum(weights[seed] for seed in valid)
    teleport = {seed: weights[seed] / total for seed in valid}
    rank = {node: teleport.get(node, 0.0) for node in nodes}
    for _ in range(PAGERANK_ITERATIONS):
        nxt = {node: (1 - PAGERANK_DAMPING) * teleport.get(node, 0.0) for node in nodes}
        dangling = 0.0
        for node in nodes:
            neighbors = [neighbor for neighbor in graph.adj[node] if neighbor in node_set]
            score = rank.get(node, 0.0)
            if not neighbors:
                dangling += score
                continue
            share = PAGERANK_DAMPING * score / len(neighbors)
            for neighbor in neighbors:
                nxt[neighbor] += share
        if dangling:
            for seed in valid:
                if seed in nxt:
                    nxt[seed] += PAGERANK_DAMPING * dangling * teleport[seed]
        rank = nxt
    return rank


def rank_memories_by_graph(memories: list[dict], query: str) -> list[tuple[str, float]]:
    """Return (memory id, score) ordered by navigation relevance; empty without a literal seed."""
    graph = build_graph(memories)
    seeds = find_seeds(graph, query)
    if not seeds:
        return []
    labels = propagate_labels(graph)
    communities = {labels[seed] for seed in seeds}
    candidates = {node for node, community in labels.items() if community in communities}
    candidates.update(seeds)
    scores = personalized_pagerank(graph, seeds, candidates)
    ranked: dict[str, float] = {}
    for memory_id, edges in graph.memory_edges.items():
        # Max endpoint relevance: a verbose memory gains nothing from more edges.
        best = max((max(scores.get(s, 0.0), scores.get(o, 0.0)) for s, o in edges), default=0.0)
        if best > 0:
            ranked[memory_id] = best
    return sorted(ranked.items(), key=lambda item: (-item[1], item[0]))
