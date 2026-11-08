"""Relevance-first recall over one user's memories without a vector store.

Two independent routes, fused by reciprocal rank like graph-memory's
``mergeTurnMemoryRanks``:

1. lexical: BM25 over summary + source question, with an IDF-coverage gate so
   a query that shares only common words recalls nothing;
2. navigation: literal SPO term seeds -> LPA community -> PPR (``graph``).

The caller supplies only rows already filtered by ``user_id``.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field

from open_webui.utils.user_memory.graph import rank_memories_by_graph
from open_webui.utils.user_memory.text import render_memory_block, tokenize

BM25_K1 = 1.2
BM25_B = 0.75
MIN_COVERAGE = 0.34
GRAPH_RELATIVE_FLOOR = 0.25
USEFUL_BOOST = 0.1
DEFAULT_TOP_K = 5
DEFAULT_TOKEN_BUDGET = 1200


@dataclass
class RecallResult:
    memory_ids: list[str] = field(default_factory=list)
    block: str = ""
    items: list[dict] = field(default_factory=list)


def _document(memory: dict) -> list[str]:
    parts = [memory.get("content") or "", memory.get("source_question") or ""]
    for triple in memory.get("triples") or []:
        if isinstance(triple, dict):
            parts.append(f"{triple.get('subject', '')} {triple.get('object', '')}")
    return tokenize(" ".join(parts))


def lexical_rank(memories: list[dict], query: str) -> list[tuple[str, float]]:
    query_terms = list(dict.fromkeys(tokenize(query)))
    if not query_terms or not memories:
        return []
    docs = {str(memory["id"]): _document(memory) for memory in memories}
    count = len(docs)
    avg_len = sum(len(tokens) for tokens in docs.values()) / count or 1.0
    df = {term: sum(1 for tokens in docs.values() if term in tokens) for term in query_terms}
    idf = {term: math.log(1 + (count - df[term] + 0.5) / (df[term] + 0.5)) for term in query_terms}
    total_idf = sum(idf.values()) or 1.0
    ranked: list[tuple[str, float]] = []
    for memory_id, tokens in docs.items():
        if not tokens:
            continue
        freq: dict[str, int] = {}
        for token in tokens:
            freq[token] = freq.get(token, 0) + 1
        matched = [term for term in query_terms if term in freq]
        if not matched:
            continue
        coverage = sum(idf[term] for term in matched) / total_idf
        if coverage < MIN_COVERAGE:
            continue
        score = 0.0
        for term in matched:
            tf = freq[term]
            score += idf[term] * tf * (BM25_K1 + 1) / (
                tf + BM25_K1 * (1 - BM25_B + BM25_B * len(tokens) / avg_len)
            )
        ranked.append((memory_id, score))
    return sorted(ranked, key=lambda item: (-item[1], item[0]))


def recall(
    memories: list[dict],
    query: str,
    *,
    top_k: int = DEFAULT_TOP_K,
    token_budget: int = DEFAULT_TOKEN_BUDGET,
    exclude_ids: set[str] | None = None,
    exclude_chat_id: str | None = None,
) -> RecallResult:
    exclude_ids = exclude_ids or set()
    eligible = [
        memory for memory in memories
        if int(memory.get("rating") or 0) >= 0
        and str(memory["id"]) not in exclude_ids
        and not (exclude_chat_id and memory.get("source_chat_id") == exclude_chat_id)
    ]
    if not eligible or not query.strip() or top_k <= 0:
        return RecallResult()

    lexical = lexical_rank(eligible, query)
    graph = rank_memories_by_graph(eligible, query)
    if graph:
        floor = graph[0][1] * GRAPH_RELATIVE_FLOOR
        graph = [item for item in graph if item[1] >= floor]

    by_id = {str(memory["id"]): memory for memory in eligible}
    fused: dict[str, dict] = {}
    for route, ranking in (("lexical", lexical), ("graph", graph)):
        for index, (memory_id, _) in enumerate(ranking):
            entry = fused.setdefault(memory_id, {"score": 0.0, "lexical_rank": math.inf})
            entry["score"] += 1.0 / (index + 1)
            if route == "lexical":
                entry["lexical_rank"] = index
    for memory_id, entry in fused.items():
        if int(by_id[memory_id].get("rating") or 0) > 0:
            entry["score"] += USEFUL_BOOST
    order = sorted(
        fused,
        key=lambda memory_id: (
            -fused[memory_id]["score"],
            fused[memory_id]["lexical_rank"],
            -int(by_id[memory_id].get("updated_at") or 0),
            memory_id,
        ),
    )[:top_k]
    items = [by_id[memory_id] for memory_id in order]
    block, ids = render_memory_block(items, token_budget=token_budget)
    chosen = [by_id[memory_id] for memory_id in ids]
    return RecallResult(memory_ids=ids, block=block, items=chosen)
