"""Bounded Library retrieval, reusing the existing BM25 and PageRank helpers.

The service performs owner/version filtering and SQL candidate selection first.
The additional pure-function checks make a graph artifact unable to expand the
selected document range. HippoRAG-style entity/paragraph navigation is combined
with lexical candidates; this is not a copy of its embedding-dependent service.
"""

from __future__ import annotations

from open_webui.utils.library.graph_index import _present
from open_webui.utils.user_memory.graph import NavigationGraph, personalized_pagerank
from open_webui.utils.user_memory.recall import lexical_rank
from open_webui.utils.user_memory.text import normalize_term, estimate_tokens

MAX_CANDIDATES = 2000


def search_library(query: str, blocks: list[dict], graphs: list[dict] | None = None,
                   *, user_id: str, document_ids: set[str] | None = None,
                   limit: int = 8, token_budget: int = 4000, vector_rank=None) -> dict:
    scoped = [b for b in blocks if b.get("user_id") == user_id
              and (document_ids is None or b.get("document_id") in document_ids)]
    if len(scoped) > MAX_CANDIDATES:
        raise ValueError("library_candidates_not_bounded")
    by_id = {b["id"]: b for b in scoped}
    vector_rank = [(identity, score) for identity, score in (vector_rank or []) if identity in by_id][:40]
    if not query.strip() or not scoped or limit <= 0:
        return {"status": "no_results", "results": []}
    original_lexical = lexical_rank([{"id": b["id"], "content": b["text"],
                             "source_question": b.get("title", "")} for b in scoped], query)
    translated_lexical = lexical_rank([
        {"id": b["id"], "content": "\n".join(b.get("search_translations") or [])}
        for b in scoped if b.get("search_translations")
    ], query)
    lexical = lexical_rank([{"id": b["id"],
                             "content": "\n".join([b["text"], *(b.get("search_translations") or [])]),
                             "source_question": b.get("title", "")} for b in scoped], query) if translated_lexical else original_lexical
    nav, entity_labels, block_edges = NavigationGraph(), {}, {}
    for graph in graphs or []:
        if graph.get("user_id") != user_id or (document_ids is not None and graph.get("document_id") not in document_ids):
            continue
        valid = {bid for bid, b in by_id.items() if b["document_id"] == graph.get("document_id")
                 and b.get("parse_version") == graph.get("parse_version")}
        entities = {}
        for entity in graph.get("entities", []):
            ids = valid.intersection(entity.get("block_ids") or [])
            if not ids:
                continue
            node = "entity:" + entity["id"]
            entities[entity["id"]] = node
            entity_labels[node] = normalize_term(entity["label"])
            nav.adj.setdefault(node, [])
            for bid in ids:
                paragraph = "block:" + bid
                nav.adj.setdefault(paragraph, []).append(node)
                nav.adj[node].append(paragraph)
                block_edges.setdefault(bid, set()).add(node)
        for relation in graph.get("relations", []):
            source, target = entities.get(relation["source"]), entities.get(relation["target"])
            proofs = [p for p in relation.get("evidence", []) if p.get("block_id") in valid]
            if source and target and proofs:
                nav.adj[source].append(target)
                nav.adj[target].append(source)
    normalized_query = normalize_term(query)
    seeds = [node for node, label in entity_labels.items() if len(label) >= 2 and _present(label, normalized_query)]
    seeds = sorted(seeds)[:64]
    seeds.extend("block:" + bid for bid, _ in lexical[:6] if "block:" + bid in nav.adj)
    seeds.extend("block:" + bid for bid, _ in vector_rank[:6] if "block:" + bid in nav.adj)
    # Two-hop expansion keeps popular entities from traversing the entire corpus.
    candidates, frontier = set(seeds), set(seeds)
    for _ in range(2):
        nxt = {v for node in frontier for v in nav.adj.get(node, [])} - candidates
        frontier = set(sorted(nxt)[:max(0, MAX_CANDIDATES * 2 - len(candidates))])
        candidates.update(frontier)
    rank = personalized_pagerank(nav, seeds, candidates)
    graph_rank = sorted(((bid, rank.get("block:" + bid, 0)) for bid in by_id
                         if rank.get("block:" + bid, 0) > 0), key=lambda x: (-x[1], x[0]))
    fused = {}
    for ranking in (lexical, graph_rank, vector_rank):
        for index, (bid, _) in enumerate(ranking):
            fused[bid] = fused.get(bid, 0) + 1 / (60 + index + 1)
    results, tokens, seen = [], 0, set()
    per_document = {}
    for bid in sorted(fused, key=lambda key: (-fused[key], key)):
        b = by_id[bid]
        fingerprint = normalize_term(b["text"])
        if fingerprint in seen:
            continue
        # Keep room for multiple documents in broad retrieval.
        if len({b["document_id"] for b in scoped}) > 1 and per_document.get(b["document_id"], 0) >= max(2, (limit + 1) // 2):
            continue
        excerpt = b["text"][:3200]
        cost = estimate_tokens(excerpt)
        if tokens + cost > token_budget:
            continue
        seen.add(fingerprint)
        tokens += cost
        per_document[b["document_id"]] = per_document.get(b["document_id"], 0) + 1
        results.append({"source_id": f"library:{b.get('paper_id') or b['document_id']}:{bid}",
                        "block_id": bid, "document_id": b["document_id"],
                        "paper_id": b.get("paper_id"), "title": b.get("title", ""),
                        "page_index": b["page_index"], "page": b["page_index"] + 1,
                        "bbox": b.get("bbox"), "parse_version": b.get("parse_version"),
                        "text": excerpt, "score": round(fused[bid], 6),
                        "routes": [route for route, ranking in (("lexical", original_lexical),
                                   ("translation", translated_lexical), ("graph", graph_rank), ("vector", vector_rank))
                                   if any(key == bid for key, _ in ranking)]})
        if len(results) >= min(20, limit):
            break
    return {"status": "ready" if results else "no_results", "results": results}
