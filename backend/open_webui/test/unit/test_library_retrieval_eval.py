"""Offline retrieval evaluation on a small labeled corpus: keyword, vector, graph and fused routes.

The corpus is synthetic but shaped like parsed papers: body paragraphs with graph entities
(aliases in Chinese and abbreviations), plus captions and tables that carry no entity.
Embeddings are deterministic: a small bilingual concept lexicon stands in for a multilingual
encoder that knows common words in both languages but not rare acronyms (EDMD, MPC, QM9, QP).
"""

import hashlib
import math

import numpy as np
import pytest

from open_webui.utils.library import search

USER = "owner"
VECTOR_DEPTH = 8
PAPERS = {
    "koopman": ("Koopman control of soft continuum robots", [
        ("k1", "We model the soft continuum robot with a Koopman operator learned from actuation data.", "text"),
        ("k2", "The lifted Koopman operator model is linear and enables model predictive control in real time.", "text"),
        ("k3", "Fig. 3. Tracking errors of the Koopman-based MPC on the figure-eight trajectory.", "caption"),
        ("k4", "Training data were collected over 40 minutes of random pressure inputs.", "text"),
        ("k5", "Table II. Root-mean-square tracking error for three controllers.", "table"),
        ("k6", "Extended dynamic mode decomposition (EDMD) approximates the Koopman operator from snapshots.", "text"),
    ]),
    "shape": ("Shape estimation of continuum robots", [
        ("s1", "Continuum robots are described by polynomial curvature coefficients.", "text"),
        ("s2", "A multiple-model fusion estimates the whole shape from sparse tip measurements.", "text"),
        ("s3", "Fig. 2. Shape reconstruction errors versus the number of sensors.", "caption"),
        ("s4", "The prototype uses three tendons and a magnetic tracker.", "text"),
    ]),
    "mpc": ("A survey of model predictive control", [
        ("m1", "Model predictive control optimizes a finite-horizon cost at every sampling step.", "text"),
        ("m2", "With linear models the MPC problem is a quadratic program solved within milliseconds.", "text"),
        ("m3", "Nonlinear MPC needs warm starts to meet timing constraints.", "text"),
    ]),
    "gnn": ("Graph neural networks for molecules", [
        ("g1", "Graph neural networks predict molecular properties from atom graphs.", "text"),
        ("g2", "Message passing aggregates neighbor features over several layers.", "text"),
        ("g3", "Training uses the QM9 dataset with random splits and a learned model.", "text"),
    ]),
}
ENTITIES = {
    "koopman": [("Koopman operator", ["Koopman算子", "KO"], ["k1", "k2", "k6"]),
                ("soft continuum robot", ["连续体机器人"], ["k1"]),
                ("model predictive control", ["MPC", "模型预测控制"], ["k2"]),
                ("extended dynamic mode decomposition", ["EDMD"], ["k6"])],
    "shape": [("continuum robots", ["连续体机器人", "continuum robot"], ["s1"]),
              ("multiple-model fusion", ["多模型融合"], ["s2"]),
              ("magnetic tracker", ["磁跟踪器"], ["s4"])],
    "mpc": [("model predictive control", ["MPC", "模型预测控制"], ["m1", "m2", "m3"]),
            ("quadratic program", ["QP", "二次规划"], ["m2"])],
    "gnn": [("graph neural networks", ["GNN", "图神经网络"], ["g1"]),
            ("message passing", ["消息传递"], ["g2"]),
            ("QM9", [], ["g3"])],
}
RELATIONS = {
    "koopman": [("Koopman operator", "model predictive control", "enables",
                 "k2", "Koopman operator model is linear and enables model predictive control"),
                ("Koopman operator", "soft continuum robot", "models",
                 "k1", "the soft continuum robot with a Koopman operator")],
    "mpc": [("model predictive control", "quadratic program", "is solved as",
             "m2", "the MPC problem is a quadratic program")],
}
LEXICON = {
    "robot": ("robot", "机器人"), "continuum": ("continuum", "连续体"), "control": ("control", "控制"),
    "model": ("model", "模型"), "shape": ("shape", "形状"), "estimate": ("estimat", "估计"),
    "error": ("error", "误差"), "tracking": ("tracking", "跟踪"), "linear": ("linear", "线性"),
    "fast": ("real time", "millisecond", "fast", "快", "实时"), "graph": ("graph", "图"),
    "neural": ("neural", "神经"), "molecule": ("molecul", "分子"), "sensor": ("sensor", "传感"),
    "data": ("data", "数据"), "training": ("training", "训练"), "operator": ("operator", "算子"),
    "predictive": ("predictive", "预测"), "message": ("message", "消息"), "koopman": ("koopman",),
    "approximate": ("approximat", "近似"), "fusion": ("fusion", "融合"),
}
# (query, graded relevance)
QUERIES = [
    ("Koopman算子如何用于连续体机器人的控制？", {"k1": 2, "k2": 1, "k6": 1}),
    ("tracking error of the Koopman MPC", {"k3": 2, "k5": 2, "k2": 1}),
    ("连续体机器人的形状估计", {"s1": 2, "s2": 2, "s3": 1, "k1": 1}),
    ("why does a linear model make model predictive control fast", {"m2": 2, "k2": 2, "m1": 1}),
    ("EDMD 如何近似算子", {"k6": 2, "k1": 1}),
    ("图神经网络 消息传递", {"g1": 2, "g2": 2}),
    ("MPC 与二次规划", {"m2": 2, "m1": 1, "m3": 1}),
    ("QM9 数据集", {"g3": 2}),
    ("how many sensors does shape reconstruction need", {"s3": 2, "s2": 1}),
    # Multi-hop: the QP alias reaches MPC in the survey, whose synonym leads to the robot paper.
    ("用二次规划求解的控制器用于哪种机器人模型？", {"m2": 2, "k2": 2, "k1": 1}),
]


def _concept(name: str) -> np.ndarray:
    seed = int.from_bytes(hashlib.sha256(name.encode()).digest()[:8], "little")
    return np.random.default_rng(seed).standard_normal(64)


def _embed(text: str) -> np.ndarray:
    lowered = text.lower()
    vector = sum((_concept(name) for name, forms in LEXICON.items() if any(form in lowered for form in forms)),
                 0.7 * _concept("noise:" + text))
    return vector / np.linalg.norm(vector)


def corpus():
    blocks, graphs, vectors = [], [], {}
    for paper, (title, rows) in PAPERS.items():
        for index, (identity, text, kind) in enumerate(rows):
            blocks.append({"id": identity, "user_id": USER, "document_id": paper, "paper_id": paper,
                           "parse_version": "v1", "page_index": index // 3, "text": text, "title": title,
                           "kind": kind, "meta": {}})
            vectors[identity] = _embed(text)
        names = {}
        entities = []
        for label, aliases, block_ids in ENTITIES[paper]:
            names[label] = f"{paper}:{label}"
            entities.append({"id": names[label], "label": label, "type": "concept",
                             "aliases": aliases, "block_ids": block_ids})
        relations = [{"id": f"{paper}:{source}:{target}", "source": names[source], "target": names[target],
                      "predicate": predicate, "evidence": [{"block_id": block_id, "quote": quote}]}
                     for source, target, predicate, block_id, quote in RELATIONS.get(paper, [])]
        graphs.append({"user_id": USER, "document_id": paper, "parse_version": "v1",
                       "entities": entities, "relations": relations})
    return blocks, graphs, vectors


def _vector_rank(vectors, query):
    query_vector = _embed(query)
    scored = sorted(((identity, float(vector @ query_vector)) for identity, vector in vectors.items()),
                    key=lambda item: (-item[1], item[0]))
    # Production keeps the top 40 of thousands of blocks; on 16 blocks the same share is a short list.
    return scored[:VECTOR_DEPTH]


def _metrics(ranking: list[str], relevant: dict[str, int], k: int = 10) -> tuple[float, float]:
    top = ranking[:k]
    recall = len(set(top) & set(relevant)) / len(relevant)
    dcg = sum((2 ** relevant.get(identity, 0) - 1) / math.log2(rank + 2) for rank, identity in enumerate(top))
    ideal = sorted(relevant.values(), reverse=True)[:k]
    idcg = sum((2 ** grade - 1) / math.log2(rank + 2) for rank, grade in enumerate(ideal))
    return recall, dcg / idcg


def evaluate():
    blocks, graphs, vectors = corpus()
    by_id = {block["id"]: block for block in blocks}
    totals, rankings = {}, {}
    for query, relevant in QUERIES:
        vector_rank = _vector_rank(vectors, query)
        routes = search.rank_routes(query, by_id, graphs, user_id=USER, document_ids=None, vector_rank=vector_rank)
        fused = search.search_library(query, blocks, graphs, user_id=USER, limit=10, token_budget=100_000,
                                      vector_rank=vector_rank)["results"]
        ranked = {"keyword": [bid for bid, _ in routes["keyword"]], "vector": [bid for bid, _ in vector_rank],
                  "graph": [bid for bid, _ in routes["graph"]], "fused": [item["block_id"] for item in fused]}
        rankings[query] = ranked
        for route, ranking in ranked.items():
            recall, ndcg = _metrics(ranking, relevant)
            total = totals.setdefault(route, [0.0, 0.0])
            total[0] += recall / len(QUERIES)
            total[1] += ndcg / len(QUERIES)
    return totals, rankings


def test_fused_retrieval_beats_every_single_route_on_the_labeled_corpus():
    totals, _ = evaluate()
    print({route: {"recall@10": round(recall, 3), "ndcg@10": round(ndcg, 3)} for route, (recall, ndcg) in totals.items()})
    for route in ("keyword", "vector", "graph"):
        assert totals["fused"][1] > totals[route][1], (route, totals)
        assert totals["fused"][0] >= totals[route][0], (route, totals)
    assert totals["fused"][0] >= 0.9 and totals["fused"][1] >= 0.8


def test_captions_and_tables_without_entities_are_not_demoted_below_weaker_hits():
    def block(identity, text, kind="text"):
        return {"id": identity, "user_id": USER, "document_id": "d", "paper_id": "p", "parse_version": "v1",
                "page_index": 0, "text": text, "title": "Soft actuators", "kind": kind, "meta": {}}

    blocks = [block("c1", "Fig. 4. Hysteresis loop of the tendon actuator at 2 Hz.", "caption"),
              block("e1", "The tendon actuator shows hysteresis that the feedback controller compensates."),
              block("e2", "The feedback controller runs at 500 Hz on an embedded board.")]
    graph = {"user_id": USER, "document_id": "d", "parse_version": "v1", "relations": [], "entities": [
        {"id": "a", "label": "tendon actuator", "block_ids": ["e1"]},
        {"id": "f", "label": "feedback controller", "block_ids": ["e1", "e2"]}]}
    # The caption leads both keyword and vector routes; the entity block must not win by a graph re-vote.
    found = search.search_library("hysteresis loop of the tendon actuator", blocks, [graph], user_id=USER,
                                  vector_rank=[("c1", 0.8), ("e1", 0.7), ("e2", 0.3)])["results"]
    assert [item["block_id"] for item in found] == ["c1", "e1", "e2"]
    assert "graph" not in found[1]["routes"]
    _, rankings = evaluate()
    assert set(rankings["tracking error of the Koopman MPC"]["fused"][:2]) == {"k3", "k5"}
    assert rankings["how many sensors does shape reconstruction need"]["fused"][0] == "s3"


def test_aliases_seed_the_graph_and_synonym_edges_cross_papers():
    blocks, graphs, _ = corpus()
    by_id = {block["id"]: block for block in blocks}
    # A Chinese alias seeds the shape paper's entity; the shared alias reaches the Koopman paper's robot.
    routes = search.rank_routes("连续体机器人的形状估计", by_id, graphs, user_id=USER, document_ids=None, vector_rank=[])
    graph = [bid for bid, _ in routes["graph"]]
    assert routes["keyword"] == [] and {"s1", "k1"} <= set(graph)
    assert not {"g1", "g2", "g3"} & set(graph)
    # An abbreviation in one paper reaches the same method named in full in another.
    routes = search.rank_routes("QP solvers", by_id, graphs, user_id=USER, document_ids=None, vector_rank=[])
    assert routes["graph"][0][0] == "m2"


def test_graph_route_does_not_revote_its_lexical_and_vector_seeds():
    blocks, graphs, vectors = corpus()
    by_id = {block["id"]: block for block in blocks}
    query = QUERIES[3][0]
    vector_rank = _vector_rank(vectors, query)
    routes = search.rank_routes(query, by_id, graphs, user_id=USER, document_ids=None, vector_rank=vector_rank)
    seeds = {bid for bid, _ in routes["keyword"][:search.SEED_BLOCKS]} | {bid for bid, _ in vector_rank[:search.SEED_BLOCKS]}
    entity_blocks = {bid for graph in graphs for entity in graph["entities"] for bid in entity["block_ids"]}
    assert routes["graph"] and not {bid for bid, _ in routes["graph"]} & (seeds & entity_blocks)


def test_stemming_matches_inflections_consistently():
    assert {search.stem(word) for word in ("estimate", "estimates", "estimated", "estimating")} == {"estimat"}
    assert {search.stem(word) for word in ("study", "studies", "studied")} == {"studi"}
    assert search.search_term("studi") in "studies" and search.search_term("studi") in "study"
    assert search.stem("networks") == "network" and search.stem("running") == "run" and search.stem("analysis") == "analysis"
    assert search.stem("does") == "does" and search.stem("LLMs") == "llm"
    assert search.canonical("Graph Neural Networks") == search.canonical("graph neural network")
    assert search.mentions(search.canonical("Koopman 算子"), search.canonical("Koopman算子的控制"))
    assert not search.mentions("mpc", search.canonical("impc control"))


def test_personalized_pagerank_teleports_in_proportion_to_seed_weights():
    from open_webui.utils.user_memory.graph import NavigationGraph, personalized_pagerank

    graph = NavigationGraph(adj={"a": ["x"], "x": ["a"], "b": ["y"], "y": ["b"]})
    nodes = set(graph.adj)
    uniform = personalized_pagerank(graph, ["a", "b"], nodes)
    assert uniform == personalized_pagerank(graph, {"a": 1.0, "b": 1.0}, nodes)
    assert uniform["x"] == pytest.approx(uniform["y"])
    weighted = personalized_pagerank(graph, {"a": 3.0, "b": 1.0}, nodes)
    assert weighted["x"] == pytest.approx(3 * weighted["y"])
