from open_webui.utils.library.graph_index import graph_from_guide
from open_webui.utils.library.usage import add_receipt


def block(identity="owned", owner="u", document="d"):
    return {"id": identity, "user_id": owner, "document_id": document, "parse_version": "v2",
            "meta": {"region_id": "page-1-region-abc"}, "text": "Method Alpha uses Dataset Beta."}


def record():
    return {"entities": [{"name": name, "type": kind, "source_ids": ["page-1-region-abc"]}
                         for name, kind in (("Method Alpha", "method"), ("Dataset Beta", "dataset"))],
            "relations": [{"source": "Method Alpha", "target": "Dataset Beta", "predicate": "uses",
                           "evidence": [{"source_id": "page-1-region-abc", "quote": "Method Alpha uses Dataset Beta."}]}]}


def test_cached_guide_graph_rebinds_to_owner_and_current_blocks():
    graph = graph_from_guide(record(), [block(), block("foreign", "someone-else"),
                                       {**block("stale"), "parse_version": "v1"}],
                             user_id="u", document_id="d", parse_version="v2")
    assert len(graph["entities"]) == 2 and len(graph["relations"]) == 1
    assert all(entity["block_ids"] == ["owned"] for entity in graph["entities"])
    assert graph["relations"][0]["evidence"] == [{"block_id": "owned", "quote": "Method Alpha uses Dataset Beta."}]
    assert graph["cost"] == 0 and graph["method"] == "guide"


def test_guide_graph_rejects_fabricated_quotes_and_metadata_only_sources():
    data = record()
    data["relations"][0]["evidence"][0]["quote"] = "Method Alpha outperforms Dataset Beta."
    graph = graph_from_guide(data, [block()], user_id="u", document_id="d", parse_version="v2")
    assert graph["relations"] == []
    data["entities"][0]["source_ids"] = ["page-1-author-metadata"]
    graph = graph_from_guide(data, [block()], user_id="u", document_id="d", parse_version="v2")
    assert len(graph["entities"]) == 1


def test_bad_graph_does_not_discard_completed_page_recognition():
    for data in (None, {"entities": "oops", "relations": {}},
                 {"entities": [{"name": "Alpha", "type": [], "source_ids": []}],
                  "relations": [{"source": {}, "target": []}]}):
        graph = graph_from_guide(data, [block()], user_id="u", document_id="d", parse_version="v2")
        assert graph["entities"] == [] and graph["relations"] == []


def test_local_algorithm_numbers_resolve_only_in_the_defining_document():
    from open_webui.utils.library.graph_analysis import _concepts
    from open_webui.utils.library.graph_index import is_locator

    names = []
    for doc, method in [("a", "PivotWalkerMotionPlanning"), ("b", "TumblingCorrection")]:
        sources = [{**block(document=doc), "text": "Algorithm 4 uses Dataset Beta."},
                   {**block("definition", document=doc), "kind": "algorithm",
                    "text": f"Algorithm 4: {method}.\nRequire: initial positions."}]
        data = record()
        data["entities"][0]["name"] = "Algorithm 4"
        data["relations"][0].update(source="Algorithm 4",
            evidence=[{"source_id": "page-1-region-abc", "quote": "Algorithm 4 uses Dataset Beta."}])
        sources[1]["meta"] = {"region_id": "algorithm-title"}
        graph = graph_from_guide(data, sources, user_id="u", document_id=doc, parse_version="v2")
        node, dataset = graph["entities"]
        assert node["label"] == method and node["block_ids"] == ["definition", "owned"]
        assert graph["relations"][0]["source"] == node["id"]
        names.append({**node, "paper_id": doc, "aliases": ["Algorithm 4"]})
        assert len(graph_from_guide(data, sources[:1], user_id="u",
                                    document_id=doc, parse_version="v2")["entities"]) == 1
    assert len(_concepts(names)) == 2
    assert all(map(is_locator, ("Algorithm 4", "Fig. 2", "Eq. (8)", "公式（２）", "表 1")))
    assert not any(map(is_locator, ("3D location", "OctoMag", "Algorithm 4-based planning")))


def test_usage_normalizes_native_and_compatible_cache_receipts():
    total = {}
    add_receipt(total, {"usage": {"prompt_tokens": 1000, "completion_tokens": 100,
                                  "prompt_tokens_details": {"cached_tokens": 800}}})
    add_receipt(total, {"usage": {"input_tokens": 50, "output_tokens": 20,
                                  "cache_read_input_tokens": 200, "cache_creation_input_tokens": 10}})
    assert total == {"model_calls": 2, "input_tokens": 1260, "output_tokens": 120,
                     "cache_read_tokens": 1000, "total_tokens": 1380}


def test_reference_doi_reuses_bibliography_normalization():
    from open_webui.utils.library.guide import references
    items = references({0: {'regions': [{'kind': 'reference', 'text': 'An example reference', 'label': '[1]',
                                        'ref': {'doi': 'https://doi.org/10.1234/EXAMPLE.'}}]}})
    assert items[0]['doi'] == '10.1234/example'


def test_guide_maps_provider_entity_categories_without_relaxing_evidence():
    data = record()
    data['entities'][0]['type'] = 'algorithm'
    data['entities'][1]['type'] = 'benchmark'
    graph = graph_from_guide(data, [block()], user_id='u', document_id='d', parse_version='v2')
    assert {entity['type'] for entity in graph['entities']} == {'method', 'concept'}
    assert len(graph['relations']) == 1
    data['relations'][0]['evidence'][0]['quote'] = 'Dataset Beta is useful.'
    assert not graph_from_guide(data, [block()], user_id='u', document_id='d', parse_version='v2')['relations']


def test_paper_prompt_graph_contract_matches_the_parser():
    import re
    from open_webui.utils.library import guide
    from open_webui.utils.library.graph_index import ENTITY_TYPES, MAX_ALIASES

    paper = guide.prompt("paper", target_language="zh-CN")
    contract = paper[paper.index("- graph:"):]
    for key in ('"source_ids"', '"source_id"', '"quote"', '"predicate"', '"source"', '"target"', '"evidence"'):
        assert key in contract
    listed = re.search(r"type is one of ([a-z, ]+)", contract).group(1)
    assert {item.strip() for item in listed.split(",")} == ENTITY_TYPES
    assert "24 entities and 32 relations" in contract and "8 or more characters" in contract
    assert '"aliases"' in contract and f"up to {MAX_ALIASES} other names" in contract and "2 to 160 characters" in contract
    assert "{target_language}" not in paper


def test_aliases_are_printed_deduplicated_bounded_and_resolve_relations():
    text = "Long short-term memory (LSTM) outperforms the GRU baseline. 长短期记忆 is also used."
    source = {**block(), "text": text}
    data = {"entities": [
        {"name": "Long short-term memory", "type": "method", "source_ids": ["page-1-region-abc"],
         "aliases": ["LSTM", " lstm ", "Long Short-Term  Memory", "长短期记忆", "Invented name", "x", 7, "L" * 161]},
        {"name": "GRU", "type": "method", "source_ids": ["page-1-region-abc"]}],
        "relations": [{"source": "LSTM", "target": "GRU", "predicate": "outperforms",
                       "evidence": [{"source_id": "page-1-region-abc", "quote": "(LSTM) outperforms the GRU baseline."}]}]}
    graph = graph_from_guide(data, [source], user_id="u", document_id="d", parse_version="v2")
    lstm, gru = graph["entities"]
    assert lstm["aliases"] == ["LSTM", "长短期记忆"] and "aliases" not in gru
    relation, = graph["relations"]
    assert (relation["source"], relation["target"]) == (lstm["id"], gru["id"])
    data["entities"][0]["aliases"] = [f"Alias {i}" for i in range(9)]
    many = graph_from_guide(data, [{**source, "text": text + " " + " ".join(f"Alias {i}." for i in range(9))}],
                            user_id="u", document_id="d", parse_version="v2")
    assert many["entities"][0]["aliases"] == [f"Alias {i}" for i in range(5)]


def test_aliases_survive_batch_merge_and_rebinding():
    from open_webui.utils.library.graph_index import GRAPH_VERSION, merge_graphs, rebind_graph

    header = {"version": GRAPH_VERSION, "user_id": "u", "document_id": "d", "parse_version": "v2"}
    first = {**header, "entities": [{"id": "e", "label": "Kalman filter", "type": "method", "block_ids": ["a"],
                                     "aliases": ["KF"]}], "relations": []}
    second = {**header, "entities": [{"id": "e", "label": "Kalman filter", "type": "method", "block_ids": ["b"],
                                      "aliases": ["kf", "卡尔曼滤波"]}], "relations": []}
    entity, = merge_graphs([first, second])["entities"]
    assert entity["aliases"] == ["KF", "卡尔曼滤波"] and entity["block_ids"] == ["a", "b"]
    rebound, = rebind_graph({**first, "entities": [entity]}, {"a": "new-a"}, user_id="u", document_id="d",
                            parse_version="v3")["entities"]
    assert rebound["aliases"] == ["KF", "卡尔曼滤波"] and rebound["block_ids"] == ["new-a"]
