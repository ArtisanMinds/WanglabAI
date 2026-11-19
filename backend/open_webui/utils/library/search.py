"""Bounded Library retrieval, reusing the existing BM25 and PageRank helpers.

Owner/version filtering happens in SQL first; a graph artifact cannot expand the selected
documents. HippoRAG-style entity/paragraph navigation is combined with lexical candidates.
"""

from __future__ import annotations

import re
from functools import lru_cache

from open_webui.utils.user_memory.graph import NavigationGraph, personalized_pagerank
from open_webui.utils.user_memory.recall import lexical_rank
from open_webui.utils.user_memory.text import _STOPWORDS, estimate_tokens, normalize_term, tokenize

MAX_CANDIDATES = 2000
RRF_K = 60
EXCERPT_CHARS = 2000
SEED_BLOCKS = 6
# HippoRAG 2 down-weights passage seeds against named entities; a graph-only hit is indirect evidence.
BLOCK_SEED_WEIGHT = 0.1
GRAPH_WEIGHT = 0.5
GRAPH_FLOOR = 0.25
SYNONYM_EDGES = 8
_ALPHA = re.compile(r"[A-Za-z]+")
_WORD = re.compile(r"[a-z0-9]+|[^\W_a-z0-9]+")


@lru_cache(maxsize=65536)
def stem(word: str) -> str:
    """Light English suffix folding (plural, -ing, -ed) shared by SQL prefilter, BM25 and entity names."""
    word = word.lower()
    if len(word) <= 3 or not word.isascii() or not word.isalpha() or word in _STOPWORDS:
        return word
    if word.endswith(("ies", "ied")) and len(word) > 4:
        return word[:-3] + "i"
    if word.endswith("sses"):
        return word[:-2]
    if word.endswith("ing") and len(word) > 5:
        word = word[:-3]
    elif word.endswith("ed") and len(word) > 4:
        word = word[:-2]
    elif word.endswith("s") and not word.endswith(("ss", "us", "is")):
        word = word[:-1]
    if len(word) > 3 and word[-1] == word[-2] and word[-1] not in "lsz":
        word = word[:-1]
    if len(word) > 3 and word[-1] in "ey":
        word = word[:-1] + ("i" if word[-1] == "y" else "")
    return word


def stem_text(text: str) -> str:
    return _ALPHA.sub(lambda match: stem(match.group()), text or "")


def search_term(token: str) -> str:
    """The SQL substring shared by every inflection of a stemmed token (studi -> stud)."""
    return token[:-1] if len(token) > 4 and token.endswith("i") and token.isalpha() else token


def canonical(text: str) -> str:
    return " ".join(stem(word) for word in _WORD.findall(normalize_term(text)))


def entity_keys(entity: dict) -> list[str]:
    names = [entity.get("label") or entity.get("name"), *(entity.get("aliases") or [])]
    return list(dict.fromkeys(key for key in (canonical(name) for name in names if isinstance(name, str))
                              if len(key) >= 2))


def mentions(key: str, form: str) -> bool:
    """Whole-word for Latin names, substring for CJK names, on canonical forms."""
    return f" {key} " in f" {form} " if key.isascii() else key in form


def rank_routes(query: str, by_id: dict[str, dict], graphs: list[dict] | None, *, user_id: str,
                document_ids: set[str] | None, vector_rank: list) -> dict[str, list[tuple[str, float]]]:
    """Each retrieval route's own ranking over already scoped blocks."""
    query_stems = stem_text(query)
    texts = {bid: stem_text(b["text"]) for bid, b in by_id.items()}
    titles = {title: stem_text(title) for title in {b.get("title", "") for b in by_id.values()}}
    translations = {bid: stem_text("\n".join(b["search_translations"]))
                    for bid, b in by_id.items() if b.get("search_translations")}
    # A query term found in no candidate (often the other language's words) cannot rank anything;
    # it must not fail the coverage gate for the terms that do occur, e.g. "EDMD 如何近似算子".
    corpus = [*texts.values(), *translations.values(), *titles.values()]
    query_stems = " ".join(term for term in dict.fromkeys(tokenize(query_stems))
                           if any(term in text for text in corpus))
    original_lexical = lexical_rank([{"id": bid, "content": texts[bid], "source_question": titles[b.get("title", "")]}
                                     for bid, b in by_id.items()], query_stems)
    translated_lexical = lexical_rank([{"id": bid, "content": text} for bid, text in translations.items()], query_stems)
    lexical = lexical_rank([{"id": bid, "content": "\n".join([texts[bid], *([translations[bid]] if bid in translations else [])]),
                             "source_question": titles[b.get("title", "")]} for bid, b in by_id.items()],
                           query_stems) if translated_lexical else original_lexical
    nav, entity_names, entity_size, synonyms = NavigationGraph(), {}, {}, {}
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
            entity_names[node] = entity_keys(entity)
            entity_size[node] = len(ids)
            for key in entity_names[node]:
                synonyms.setdefault(key, set()).add(node)
            nav.adj.setdefault(node, [])
            for bid in ids:
                paragraph = "block:" + bid
                nav.adj.setdefault(paragraph, []).append(node)
                nav.adj[node].append(paragraph)
        for relation in graph.get("relations", []):
            source, target = entities.get(relation["source"]), entities.get(relation["target"])
            proofs = [p for p in relation.get("evidence", []) if p.get("block_id") in valid]
            if source and target and proofs:
                nav.adj[source].append(target)
                nav.adj[target].append(source)
    # HippoRAG 2 synonym edges: the same name or alias in two papers joins their subgraphs.
    linked, degree = set(), {}
    for key in sorted(synonyms):
        members = sorted(synonyms[key])
        for index, node in enumerate(members):
            for other in members[index + 1:]:
                if degree.get(node, 0) >= SYNONYM_EDGES:
                    break
                if (node, other) in linked or degree.get(other, 0) >= SYNONYM_EDGES:
                    continue
                linked.add((node, other))
                degree[node], degree[other] = degree.get(node, 0) + 1, degree.get(other, 0) + 1
                nav.adj[node].append(other)
                nav.adj[other].append(node)
    query_form = canonical(query)
    named = [node for node, keys in entity_names.items() if any(mentions(key, query_form) for key in keys)]
    # Specific (longer) names seed first; an entity found in many blocks teleports less mass.
    named = sorted(named, key=lambda node: (-max(map(len, entity_names[node])), node))[:64]
    seeds = {node: 1 / entity_size[node] for node in named}
    seeded_blocks = set()
    for ranking in (lexical, vector_rank):
        top = [(bid, score) for bid, score in ranking[:SEED_BLOCKS] if score > 0 and "block:" + bid in nav.adj]
        best = max((score for _, score in top), default=0)
        for bid, score in top:
            seeds["block:" + bid] = max(seeds.get("block:" + bid, 0), BLOCK_SEED_WEIGHT * score / best)
            seeded_blocks.add(bid)
    # Bounded expansion keeps popular entities from traversing the entire corpus.
    candidates, frontier = set(seeds), set(seeds)
    for _ in range(3):
        nxt = {v for node in frontier for v in nav.adj.get(node, [])} - candidates
        frontier = set(sorted(nxt)[:max(0, MAX_CANDIDATES * 2 - len(candidates))])
        candidates.update(frontier)
    rank = personalized_pagerank(nav, seeds, candidates)
    # Seeds already hold a lexical/vector vote; the graph route adds only blocks reached through it
    # that carry a real share of the strongest block's mass, not the tail of a weak seed.
    floor = GRAPH_FLOOR * max((rank.get("block:" + bid, 0) for bid in by_id), default=0)
    graph_rank = sorted(((bid, rank.get("block:" + bid, 0)) for bid in by_id
                         if bid not in seeded_blocks and rank.get("block:" + bid, 0) > max(floor, 0)),
                        key=lambda x: (-x[1], x[0]))
    return {"lexical": original_lexical, "translation": translated_lexical, "keyword": lexical,
            "graph": graph_rank, "vector": vector_rank}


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
    routes = rank_routes(query, by_id, graphs, user_id=user_id, document_ids=document_ids, vector_rank=vector_rank)
    original_lexical, translated_lexical, lexical, graph_rank = (
        routes[name] for name in ("lexical", "translation", "keyword", "graph"))
    fused = {}
    for ranking, weight in ((lexical, 1), (graph_rank, GRAPH_WEIGHT), (vector_rank, 1)):
        for index, (bid, _) in enumerate(ranking):
            fused[bid] = fused.get(bid, 0) + weight / (RRF_K + index + 1)
    terms = [search_term(term) for term in tokenize(stem_text(query))]
    results, tokens, seen, deferred = [], 0, set(), []
    per_document, multiple = {}, len({b["document_id"] for b in scoped}) > 1
    cap = max(2, (limit + 1) // 2)
    wanted = min(20, limit)

    def take(bid):
        nonlocal tokens
        b = by_id[bid]
        excerpt = _excerpt(b["text"], terms)
        cost = estimate_tokens(excerpt)
        if tokens + cost > token_budget:
            return
        tokens += cost
        per_document[b["document_id"]] = per_document.get(b["document_id"], 0) + 1
        meta = b.get("meta") or {}
        results.append({"source_id": f"library:{b.get('paper_id') or b['document_id']}:{bid}",
                        "block_id": bid, "document_id": b["document_id"],
                        "paper_id": b.get("paper_id"), "title": b.get("title", ""),
                        "page_index": b["page_index"], "page": b["page_index"] + 1,
                        "bbox": b.get("bbox"), "parse_version": b.get("parse_version"),
                        "kind": b.get("kind"), "region_id": meta.get("region_id"),
                        **({"label": meta["label"]} if meta.get("label") else {}),
                        "material_region_ids": meta.get("material_region_ids", []),
                        # 1.0 means first in all three fused routes.
                        "text": excerpt, "score": round(fused[bid] * (RRF_K + 1) / (2 + GRAPH_WEIGHT), 6),
                        "routes": [route for route, ranking in (("lexical", original_lexical),
                                   ("translation", translated_lexical), ("graph", graph_rank), ("vector", vector_rank))
                                   if any(key == bid for key, _ in ranking)]})

    for bid in sorted(fused, key=lambda key: (-fused[key], key)):
        b = by_id[bid]
        fingerprint = normalize_term(b["text"])
        if fingerprint in seen:
            continue
        seen.add(fingerprint)
        # Keep room for several documents in broad retrieval; skipped hits refill unused slots.
        if multiple and per_document.get(b["document_id"], 0) >= cap:
            deferred.append(bid)
            continue
        take(bid)
        if len(results) >= wanted:
            break
    for bid in deferred:
        if len(results) >= wanted:
            break
        take(bid)
    return {"status": "ready" if results else "no_results", "results": results}


def _excerpt(text: str, terms: list[str], limit: int = EXCERPT_CHARS) -> str:
    """A long block is cut to a window around its first query term, marked with ellipses."""
    if len(text) <= limit:
        return text
    lowered = text.lower()
    positions = [lowered.find(term) for term in terms]
    start = min((p for p in positions if p >= 0), default=0)
    start = max(0, min(start - limit // 4, len(text) - limit))
    window = text[start:start + limit]
    return ("…" if start else "") + window + ("…" if start + limit < len(text) else "")
