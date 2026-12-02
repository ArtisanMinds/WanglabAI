import asyncio
import json
import time

from fastapi.testclient import TestClient
import pytest

from open_webui.utils.library import graph_client, guide
from open_webui.utils.library.graph_index import graph_from_guide
from open_webui.utils.library.local_graph_runtime import Submission, TaskQueue, create_app


def submission(scope, key, prompt=None):
    return Submission(scope=scope, key=key, system="", prompt=prompt or key)


class Runtime:
    """Starts every handed task at once; "waiting" keeps running until it is cancelled."""

    active = False
    loaded = False

    def __init__(self):
        self.order = []
        self.cancelled = []
        self.events = []

    def installed(self):
        return True

    def exchange(self, submissions, timeout):
        self.active = self.loaded = True
        events, self.events = self.events, []
        for task_id, system, prompt in submissions:
            self.order.append(prompt)
            events.append(("running", task_id))
            if prompt != "waiting":
                self.events.append(("completed", task_id, "{}"))
        time.sleep(min(timeout, .01))
        return events

    def cancel(self, task_id):
        self.cancelled.append(task_id)

    def close(self):
        self.active = self.loaded = False


def test_graph_contract_authentication_bounds_idempotency_and_ttl():
    now = [0]
    queue = TaskQueue(Runtime(), max_pending=2, max_per_scope=1, result_ttl=3, queued_ttl=5, now=lambda: now[0])
    client = TestClient(create_app(queue, "test-token"))
    headers = {"Authorization": "Bearer test-token"}
    payload = submission("a", "1").model_dump()
    assert client.get("/health").status_code == 401
    assert client.post("/tasks", json=payload).status_code == 401
    assert client.get("/health", headers=headers).json()["installed"] is True
    first = client.post("/tasks", json=payload, headers=headers).json()
    assert first["status"] == "queued"
    assert client.post("/tasks", json=payload, headers=headers).json() == first
    assert client.post("/tasks", json={**payload, "prompt": "other"}, headers=headers).status_code == 409
    assert client.post("/tasks", json={**payload, "key": "2"}, headers=headers).status_code == 429
    assert client.post("/tasks", json={**payload, "scope": "b"}, headers=headers).status_code == 200
    assert client.post("/tasks", json={**payload, "scope": "c"}, headers=headers).status_code == 429
    path = f"/tasks/{first['id']}"
    assert client.delete(path).status_code == 401
    assert client.delete(path, headers=headers).json()["status"] == "cancelled"
    now[0] += 3
    assert client.get(path, headers=headers).status_code == 404
    now[0] += 2
    waiting = next(iter(queue.tasks.values()))
    assert client.get(f"/tasks/{waiting.id}", headers=headers).json()["error"] == "graph_queue_expired"
    assert client.post("/tasks", json=payload, headers=headers).json()["id"] != first["id"]


def test_graph_queue_hands_tasks_in_scope_rotation_while_earlier_ones_keep_running():
    async def exercise():
        runtime = Runtime()
        queue = TaskQueue(runtime)
        active = queue.submit(submission("a", "a0", "waiting"))
        a1 = queue.submit(submission("a", "a1"))
        a2 = queue.submit(submission("a", "a2"))
        b1 = queue.submit(submission("b", "b1"))
        b2 = queue.submit(submission("b", "b2"))
        worker = asyncio.create_task(queue.run())
        try:
            async with asyncio.timeout(5):
                while b2.status != "completed" or a2.status != "completed":
                    await asyncio.sleep(.01)
            assert runtime.order == ["waiting", "b1", "a1", "b2", "a2"]
            assert all(task.response(detail=True)["text"] == "{}" for task in (a1, a2, b1, b2))
            assert active.status == "running" and queue.running == 1
            assert queue.cancel(active.id).status == "cancelled"
            assert runtime.cancelled == [active.id] and not queue.assigned
            assert "text" not in active.response(detail=True)
        finally:
            queue.stop()
            await worker
        assert not runtime.loaded

    asyncio.run(exercise())


def test_graph_queue_fails_and_withdraws_a_task_that_runs_past_its_deadline():
    async def exercise():
        clock = [0.0]
        runtime = Runtime()
        queue = TaskQueue(runtime, inference_timeout=240, now=lambda: clock[0])
        task = queue.submit(submission("a", "a0", "waiting"))
        worker = asyncio.create_task(queue.run())
        try:
            async with asyncio.timeout(5):
                while task.status != "running":
                    await asyncio.sleep(.01)
                clock[0] = 240
                while task.status == "running":
                    await asyncio.sleep(.01)
            assert task.response(detail=True) == {"id": task.id, "status": "failed", "error": "graph_inference_timeout"}
            assert runtime.cancelled == [task.id]
        finally:
            queue.stop()
            await worker

    asyncio.run(exercise())


@pytest.mark.parametrize('heading', ['作者简介：', 'Author biographies', 'About the authors:', 'Additional information',
                                    'REFERENCES AND NOTES', 'Acknowledgments', 'Author contributions', 'Competing interests'])
def test_graph_omits_only_standalone_metadata_heading_batches_without_changing_paid_batches(monkeypatch, heading):
    regions = [{'kind': 'paragraph', 'bbox': None, 'text': f'Method {index} measures force.'} for index in range(20)]
    pages = {0: {'regions': [*regions, {'kind': 'heading', 'bbox': None, 'text': heading}]}}
    original = list(graph_client._source_batches(pages))
    assert len(original) == 2
    assert list(graph_client.batches(pages)) == original[:1]
    mixed = {0: {'regions': [regions[0], {'kind': 'heading', 'bbox': None, 'text': heading}]}}
    assert list(graph_client.batches(mixed)) == list(graph_client._source_batches(mixed))
    if heading != 'REFERENCES AND NOTES':
        body = {0: {'regions': [{'kind': 'paragraph', 'bbox': None, 'text': heading}]}}
        assert list(graph_client.batches(body)) == list(graph_client._source_batches(body))
    scope, language = 'user:test', 'zh-CN'
    system = guide.skill()['local_graph'].replace('{target_language}', language)
    key = graph_client.cache_key('graph-regions', scope, graph_client.REVISION, graph_client.GRAPH_VERSION, system,
        json.dumps([{field: item[field] for field in ('id', 'kind', 'text')} for item in original[0]], ensure_ascii=False))
    seen, progress = [], []
    async def read(cache_key):
        assert cache_key == key
        seen.append(cache_key)
        return {'entities': [], 'relations': []}
    async def unexpected(*args, **kwargs):
        pytest.fail('all research batches are already saved')
    async def report(plan, done, total, **kwargs):
        progress.append((done, total))
    monkeypatch.setenv('LIBRARY_GRAPH_URL', 'http://unused')
    monkeypatch.setenv('LIBRARY_SEMANTIC_TOKEN', 'test-token')
    monkeypatch.setattr(graph_client, 'generate', unexpected)
    result = asyncio.run(graph_client.from_pages(pages, scope=scope, language=language,
        read_cache=read, write_cache=unexpected, report_progress=report))
    assert result == {'entities': [], 'relations': []}
    assert seen == [key] and progress == [(1, 1)]

    cache, calls = {}, []
    async def split(client, scope, system, prompt, **kwargs):
        passages = json.loads(prompt)
        calls.append(passages)
        if len(passages) > 1:
            raise ValueError('graph_output_truncated')
        assert passages[0]['text'] == regions[0]['text']
        return {'entities': [], 'relations': []}
    async def read_split(key):
        return cache.get(key)
    async def write_split(key, value):
        cache[key] = value
    monkeypatch.setattr(graph_client, 'generate', split)
    for _ in range(2):
        assert asyncio.run(graph_client.from_pages(mixed, scope=scope, language=language,
            read_cache=read_split, write_cache=write_split)) == result
    assert len(calls) == 2


def test_graph_segments_keep_each_quoted_clause_and_rebind_to_the_original_region(monkeypatch):
    first = "Finite element analysis estimates stress concentration."
    last = "A numerical mesh resolves the displacement field."
    region = {"kind": "text", "bbox": None, "text": first.ljust(6000) + last}
    pages = {0: {"regions": [region]}}
    source_id = guide._anchor_regions([region], 0)[0]["region_id"]
    cache, requests = {}, []
    monkeypatch.setenv("LIBRARY_GRAPH_URL", "http://unused")
    monkeypatch.setenv("LIBRARY_SEMANTIC_TOKEN", "test-token")

    async def generate(client, scope, system, prompt, *, request_id):
        requests.append(request_id)
        passages = json.loads(prompt)
        assert [item["id"] for item in passages] == ["r1", "r2"]
        assert "".join(item["text"] for item in passages) == region["text"]
        entities, relations = [], []
        for passage, source, target, quote in zip(passages,
            ("Finite element analysis", "numerical mesh"), ("stress concentration", "displacement field"),
            (first, last), strict=True):
            assert quote in passage["text"]
            entities.extend({"name": name, "type": "concept", "source_ids": [passage["id"]]}
                            for name in (source, target))
            relations.append({"source": source, "target": target, "predicate": "estimates",
                              "evidence": [{"source_id": passage["id"], "quote": quote}]})
        return {"entities": entities, "relations": relations}

    async def read(key):
        return cache.get(key)

    async def write(key, data):
        cache[key] = data

    monkeypatch.setattr(graph_client, "generate", generate)

    async def exercise():
        options = dict(scope="user:test", language="en", read_cache=read, write_cache=write)
        result = await graph_client.from_pages(pages, **options, request_id="first")
        assert len(result["entities"]) == 4
        assert all(entity["source_ids"] == [source_id] for entity in result["entities"])
        assert [edge["evidence"] for edge in result["relations"]] == [
            [{"source_id": source_id, "quote": quote}] for quote in (first, last)
        ]
        batch, = graph_client.batches(pages)
        previous_prompt = json.dumps([{key: item[key] for key in ("id", "kind", "text")} for item in batch],
                                     ensure_ascii=False)
        previous_key = graph_client.cache_key("graph-regions", options["scope"], graph_client.REVISION,
            graph_client.GRAPH_VERSION, guide.skill()["local_graph"].replace("{target_language}", "en"), previous_prompt)
        saved = cache[previous_key]
        assert saved["cost"] == 0
        assert all(entity["block_ids"] == [source_id] for entity in saved["entities"])
        assert await graph_client.from_pages(pages, **options, request_id="repeat") == result
        assert requests == ["first"]

    asyncio.run(exercise())


@pytest.mark.parametrize('first,last,separator,kind,names', [
    ('Fluorescence microscopy measures the sample.',
     'Finite element analysis estimates thermal diffusion.', '\n\n', 'paragraph',
     ('Fluorescence microscopy', 'sample', 'Finite element analysis', 'thermal diffusion')),
    ('FIGURE 1 Schematic showing high-resolution 4D printing techniques (e.g., DIW, VP, PolyJet, DLP, PµSL, TPP), '
     'materials (e.g., LCEs, hydrogels, and SMPs), stimuli (e.g., solvent,',
     'temperature, pH, magnetic field, light, electric field), and their representative applications in '
     'biomedical engineering, soft robotics, electronics, photonics and microfluidics.', ' ', 'caption',
     ('DIW', 'hydrogels', 'temperature', 'microfluidics')),
])
def test_graph_single_region_truncation_splits_and_resumes_cached_evidence(monkeypatch, first, last, separator, kind, names):
    region = {"kind": kind, "bbox": None, "text": first + separator + last}
    pages = {0: {"regions": [region]}}
    source_id = guide._anchor_regions([region], 0)[0]["region_id"]
    cache, requests, progress = {}, [], []
    monkeypatch.setenv("LIBRARY_GRAPH_URL", "http://unused")
    monkeypatch.setenv("LIBRARY_SEMANTIC_TOKEN", "test-token")

    async def generate(client, scope, system, prompt, *, request_id):
        passage, = json.loads(prompt)
        requests.append(passage["text"])
        if passage["text"] == region["text"]:
            raise ValueError("graph_output_truncated")
        if last in passage["text"] and request_id == "first":
            raise ValueError("graph_process_unavailable")
        source, target, quote = ((names[0], names[1], first)
                                if first in passage["text"] else
                                (names[2], names[3], last))
        return {"entities": [{"name": name, "type": "concept", "source_ids": [passage["id"]]}
                             for name in (source, target)],
                "relations": [{"source": source, "target": target, "predicate": "measures",
                               "evidence": [{"source_id": passage["id"], "quote": quote}]}]}

    async def read(key):
        return cache.get(key)

    async def write(key, data):
        cache[key] = data

    async def report(plan, done, total, *, artifact):
        progress.append((done, total))
        if artifact:
            await write(*artifact)

    monkeypatch.setattr(graph_client, "generate", generate)

    async def exercise():
        options = dict(scope="user:test", language="en", read_cache=read, write_cache=write,
                       report_progress=report)
        with pytest.raises(ValueError, match="graph_process_unavailable"):
            await graph_client.from_pages(pages, **options, request_id="first")
        assert requests == [region["text"], first, separator + last]
        assert progress == [(0, 1)]
        graph = await graph_client.from_pages(pages, **options, request_id="resume")
        assert requests == [region["text"], first, separator + last, separator + last]
        assert progress[-1] == (1, 1)
        assert len(graph["entities"]) == 4
        assert all(entity["source_ids"] == [source_id] for entity in graph["entities"])
        assert [edge["evidence"] for edge in graph["relations"]] == [
            [{"source_id": source_id, "quote": quote}] for quote in (first, last)]
        assert await graph_client.from_pages(pages, **options, request_id="repeat") == graph
        assert len(requests) == 4

    asyncio.run(exercise())


def test_graph_progress_resumes_split_and_coalesces_cached_batches(monkeypatch):
    regions = [{"kind": "paragraph", "bbox": None, "text": label * size}
               for label, size in zip("abcde", [5500, 5500, 4000, 4000, 5500], strict=True)]
    pages = {0: {"regions": regions}}
    cache, requests, counts, plans = {}, [], [], set()
    monkeypatch.setenv("LIBRARY_GRAPH_URL", "http://unused")
    monkeypatch.setenv("LIBRARY_SEMANTIC_TOKEN", "test-token")

    async def generate(client, scope, system, prompt, *, request_id):
        batch = "".join(item["text"][0] for item in json.loads(prompt))
        requests.append(batch)
        if batch == "cd":
            raise ValueError("graph_output_truncated")
        if batch == "d" and request_id == "first":
            raise ValueError("graph_process_unavailable")
        return {"entities": [], "relations": []}

    async def read(key):
        return cache.get(key)

    async def write(key, data):
        cache[key] = data

    async def report(plan, done, total, *, artifact):
        plans.add(plan)
        counts.append((done, total, artifact is not None))
        if artifact is not None:
            await write(*artifact)

    monkeypatch.setattr(graph_client, "generate", generate)

    async def exercise():
        options = dict(scope="user:test", language="en", read_cache=read, write_cache=write, report_progress=report)
        with pytest.raises(ValueError, match="graph_process_unavailable"):
            await graph_client.from_pages(pages, **options, request_id="first")
        assert requests == ["a", "b", "cd", "c", "d"]
        assert counts == [(0, 4, False), (1, 4, True), (2, 4, True)]
        assert len(cache) == 4

        counts.clear()
        await graph_client.from_pages(pages, **options, request_id="retry")
        assert requests == ["a", "b", "cd", "c", "d", "d", "e"]
        assert counts == [(2, 4, False), (3, 4, True), (4, 4, True)]
        assert len(cache) == 6

        counts.clear()
        await graph_client.from_pages(pages, **options, request_id="repeat")
        assert len(requests) == 7
        assert counts == [(4, 4, False)]
        assert len(plans) == 1

    asyncio.run(exercise())


def test_graph_resume_skips_a_bibliography_heading_only_batch(monkeypatch):
    title = {"kind": "heading", "bbox": None, "text": "REFERENCES"}
    method_title = {**title, "text": "Algorithm 1: Mesh Refinement"}
    pages = {page: {"regions": [{"kind": "paragraph", "bbox": None, "text": chr(97 + page) * 4496}]}
             for page in range(6)}
    pages[5]["regions"].append(title)
    pages[0]["regions"].insert(0, {**title, "text": "Bibliography"})
    pages[0]["regions"][1]["text"] = "a" * 4486
    cache, requests, progress = {}, [], []
    monkeypatch.setenv("LIBRARY_GRAPH_URL", "http://unused")
    monkeypatch.setenv("LIBRARY_SEMANTIC_TOKEN", "test-token")

    async def generate(client, scope, system, prompt, *, request_id):
        passages = [item["text"] for item in json.loads(prompt)]
        requests.append(passages)
        if passages == [title["text"]]:
            raise ValueError("invalid_model_result")
        return {"entities": [], "relations": []}

    async def read(key):
        return cache.get(key)

    async def write(key, data):
        cache[key] = data

    async def report(plan, done, total, *, artifact):
        progress.append((done, total))
        if artifact is not None:
            await write(*artifact)

    monkeypatch.setattr(graph_client, "generate", generate)
    assert list(graph_client.batches({0: {"regions": [method_title]}}))[0][0]["text"] == method_title["text"]

    async def exercise():
        options = dict(scope="user:test", language="en", read_cache=read, write_cache=write, report_progress=report)
        with monkeypatch.context() as before_fix:
            before_fix.setattr(graph_client, "batches", graph_client._source_batches)
            before_fix.setattr(graph_client, "_metadata_only", lambda batch: False)
            with pytest.raises(ValueError, match="invalid_model_result"):
                await graph_client.from_pages(pages, **options, request_id="first")
        assert len(requests) == 4 and requests[0][0] == "Bibliography" and requests[3] == ["REFERENCES"]
        assert len(cache) == 3 and progress[-1] == (3, 4)

        requests.clear()
        progress.clear()
        result = await graph_client.from_pages(pages, **options, request_id="retry")
        assert result == {"entities": [], "relations": []}
        assert not requests and len(cache) == 3 and progress == [(3, 3)]

    asyncio.run(exercise())


def test_local_graph_discards_supplement_lists_and_generic_headings():
    scope = dict(user_id="owner", document_id="doc", parse_version="v1")
    headings = ["Figs. S1 and S2", "Movies S1 and S2", "Tables S1 to S4", "References", "Materials and Methods"]
    blocks = [{**scope, "id": "block", "kind": "heading", "meta": {"region_id": "region"},
               "text": "\n".join([*headings, "Algorithm 4: RapidPlanner"])}]
    graph = graph_from_guide({"entities": [
        {"name": heading, "type": "concept", "source_ids": ["region"]}
        for heading in [*headings, "Algorithm 4"]
    ], "relations": []}, blocks, **scope)
    assert [entry["label"] for entry in graph["entities"]] == ["RapidPlanner"]


def test_zero_edge_guide_reviews_once_and_binds_the_original_sentence(monkeypatch):
    earlier = "Finite element analysis was introduced. Stress concentration was defined."
    sentence = r"In Eq. (1), with $x = 0.5$ and DOI 10.1000/paper.v2, FEA" + "\npredicts stress concentration."
    list_sentence = "FEA and stress concentration appear in a list."
    regions = [{"kind": "paragraph", "bbox": None, "text": passage}
               for passage in (earlier, sentence, list_sentence, sentence)]
    pages = {0: {"regions": regions}}
    cache, calls = {}, []
    monkeypatch.setenv("LIBRARY_GRAPH_URL", "http://unused")
    monkeypatch.setenv("LIBRARY_SEMANTIC_TOKEN", "test-token")

    async def generate(client, scope, system, prompt, *, request_id):
        payload = json.loads(prompt)
        if isinstance(payload, list):
            calls.append("extract")
            source_id = payload[0]["id"]
            return {"entities": [
                {"name": "Finite element analysis", "type": "method", "aliases": ["FEA"], "source_ids": [source_id]},
                {"name": "stress concentration", "type": "concept", "source_ids": [source_id]},
            ], "relations": [{"source": "Finite element analysis", "target": "stress concentration",
                              "predicate": "predicts", "evidence": [{"source_id": source_id, "quote": "fabricated"}]}]}
        calls.append("review")
        supported, = payload["candidates"]
        assert supported["sentence"] == sentence
        assert supported["entities"][0]["mention"] == "FEA"
        source, target = [entity["id"] for entity in supported["entities"]]
        valid = {"sentence_id": supported["id"], "source": source, "target": target,
                 "predicate": "predicts", "predicate_span": "predicts", "quote": "fabricated"}
        assert supported["options"] == [{"source": source, "target": target, "predicate_span": "predicts"}]
        return {"relations": [valid, {**valid, "source": "e999"}, {**valid, "predicate_span": "improves"},
                              {**valid, "sentence_id": "s2", "predicate_span": "and"}]}

    async def read(key):
        if key not in cache and calls == ["extract"]:
            return {"entities": [], "relations": [], "relation_review_version": "graph-relation-review-v2"}
        return cache.get(key)

    async def write(key, data):
        cache[key] = data

    monkeypatch.setattr(graph_client, "generate", generate)

    async def exercise():
        options = dict(scope="user:test", language="en", read_cache=read, write_cache=write)
        result = await graph_client.from_pages(pages, **options, request_id="first")
        source_id = guide._anchor_regions(regions, 0)[1]["region_id"]
        assert result["relations"] == [{"source": "Finite element analysis", "target": "stress concentration",
            "predicate": "predicts", "evidence": [{"source_id": source_id, "quote": sentence}]}]
        assert len(cache) == 2 and all(data["cost"] == 0 for data in cache.values())
        assert await graph_client.from_pages(pages, **options, request_id="repeat") == result
        assert await graph_client.review_relations(pages, result, **options) is result
        historical = {**result, "relations": []}
        assert await graph_client.review_relations(pages, historical, **options) == result
        assert calls == ["extract", "review"]

    asyncio.run(exercise())


def test_optional_review_preserves_empty_graph_on_timeout_and_propagates_cancellation(monkeypatch):
    region = {"kind": "paragraph", "bbox": None, "text": "Finite element analysis predicts stress concentration."}
    pages = {0: {"regions": [region]}}
    blocks = guide._anchor_regions([region], 0)
    graph = {"entities": [
        {"name": name, "type": "concept", "source_ids": [blocks[0]["region_id"]]}
        for name in ("Finite element analysis", "stress concentration")
    ], "relations": []}
    monkeypatch.setenv("LIBRARY_GRAPH_URL", "http://unused")
    monkeypatch.setenv("LIBRARY_SEMANTIC_TOKEN", "test-token")

    async def read(key):
        return None

    async def write(key, data):
        pytest.fail("an interrupted review must leave the cache empty")

    async def exercise():
        progress = asyncio.Event()
        options = dict(scope="user:test", language="en", read_cache=read, write_cache=write)

        async def generate(*args, **kwargs):
            progress.set()
            await asyncio.Future()

        monkeypatch.setattr(graph_client, "generate", generate)
        monkeypatch.setattr(graph_client, "REVIEW_SECONDS", .01)
        assert await graph_client.review_relations(pages, graph, **options) is graph
        assert progress.is_set()

        progress.clear()
        monkeypatch.setattr(graph_client, "REVIEW_SECONDS", 10)
        task = asyncio.create_task(graph_client.review_relations(pages, graph, **options))
        await asyncio.wait_for(progress.wait(), 2)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

    asyncio.run(exercise())


@pytest.mark.parametrize(("source", "target", "span", "sentence"), [
    ("Neural networks", "mobile robots", "rely on", "One key axis for comparing such systems is the mobility of "
     "their individual units: systems like neural networks and wireless sensor networks typically rely on fixed "
     "topology and consistent neighbour relationships, whereas mobile robots or ants may encounter each other once "
     "and never meet again."),
    ("flocking agents", "Neural networks", "encode information in", "Formations: spatial relationships provide an "
     "informational substrate over short or long timescales (examples in images from left to right: flocking "
     "agents escape predators and traps; connection strengths encode information in natural and artificial neural networks)."),
    ("depth estimation", "Surgical-SAM-2", "utilized for", r"Specifically, the $\pi^3$ model [27] is integrated to "
     "provide depth estimation, and Surgical-SAM-2 [19] is utilized for efficient segmentation of soft tissues "
     "and surgical instruments."),
    ("EPE", "Physics3D", "achieves lower", "2, our method consistently achieves lower RE and EPE than Physics3D "
     "and PhysFlow in most cases and remains competitive with GIC, demonstrating its effectiveness in estimating "
     "material properties and capturing deformation."),
    ("EPE", "PorcineEndo", "results on", "Ablation results (RE ↓ / EPE↓ / FID↓) on the PorcineEndo dataset."),
    ("Shared manipulation tasks", "Force cues", "provide force cues to", "For instance, in shared manipulation "
     "tasks, where a group of mobile agents needs to work together to move a large object, the movement of that "
     "shared object can itself provide force cues to the agents manipulating it."),
    ("depth estimation", "Gaussian splats representation", "integrate with", "We first integrate 4DGS with "
     "pre-trained depth estimation and segmentation to generate the Gaussian splats representation for the "
     "surgical scene."),
    ("Estimator", "depth", "predict", "The estimator does not predict depth."),
    ("Estimator", "depth", "predicts", "The estimator predicts depth, unless the view is occluded."),
    ("Estimator", "depth", "predicts", "The estimator predicts disparity from depth."),
    ("Estimator", "depth", "predicts", "The estimator that the baseline predicts depth with is obsolete."),
])
def test_relation_review_rejects_claims_without_adjacent_grammatical_endpoints(source, target, span, sentence):
    candidate = {"id": "s1", "sentence": sentence, "entities": [
        {"id": "e1", "name": source, "mention": source}, {"id": "e2", "name": target, "mention": target},
    ]}
    claim = {"sentence_id": "s1", "source": "e1", "target": "e2", "predicate_span": span}
    assert graph_client._selected_relations([claim], [("region", candidate)]) == []


@pytest.mark.parametrize(("source", "aliases", "target", "span", "literal", "sentence"), [
    ("4D Gaussian Splatting", ["4DGS"], "segmentation", "integrated with", "integrated with",
     "Our approach utilizes 4D Gaussian Splatting (4DGS) integrated with pre-trained segmentation and depth "
     "estimation to represent deformable tissues and tools."),
    ("Depth", [], "Finite element analysis", "was predicted by", "was\npredicted by",
     "Depth [27] was\npredicted by finite element analysis."),
])
def test_relation_review_keeps_the_literal_passive_predicate(source, aliases, target, span, literal, sentence):
    candidate = {"id": "s1", "sentence": sentence, "entities": [
        {"id": "e1", "name": source, "mention": source, "aliases": aliases},
        {"id": "e2", "name": target, "mention": target},
    ]}
    claim = {"sentence_id": "s1", "source": "e1", "target": "e2", "predicate_span": span, "predicate": "uses"}
    assert graph_client._selected_relations([claim], [("region", candidate)]) == [
        {"source": source, "target": target, "predicate": literal, "evidence": [{"source_id": "region", "quote": sentence}]}
    ]


def test_graph_table_truncation_splits_rows_keeps_headers_and_resumes(monkeypatch):
    header = '| Task | Observation dim | Action dim | Normalize Score |\n|---|---|---|---|\n'
    rows = ['| `myo-reach` | 115 | 39 | 100 |\n', '| `myo-pose` | 108 | 39 | 100 |\n',
            '| `myo-obj-hold` | 91 | 39 | 100 |\n', '| `myo-key-turn` | 93 | 39 | 100 |\n']
    region = {'kind': 'table', 'bbox': None, 'text': header + ''.join(rows)}
    pages = {0: {'regions': [region]}}
    source_id = guide._anchor_regions([region], 0)[0]['region_id']
    cache, calls = {}, []
    monkeypatch.setenv('LIBRARY_GRAPH_URL', 'http://unused')
    monkeypatch.setenv('LIBRARY_SEMANTIC_TOKEN', 'test-token')

    async def generate(client, scope, system, prompt, *, request_id):
        passage, = json.loads(prompt)
        text = passage['text']
        calls.append(text)
        assert text.startswith(header)
        if len(text.splitlines()) > 4:
            raise ValueError('graph_output_truncated')
        if rows[-1].strip() in text and request_id == 'first':
            raise ValueError('graph_process_unavailable')
        names = [row.split('`')[1] for row in rows if row.strip() in text]
        return {'entities': [{'name': name, 'type': 'task', 'source_ids': [passage['id']]}
                             for name in names], 'relations': []}

    async def read(key):
        return cache.get(key)

    async def write(key, value):
        cache[key] = value

    async def no_review(pages, graph, **kwargs):
        return graph

    monkeypatch.setattr(graph_client, 'generate', generate)
    monkeypatch.setattr(graph_client, 'review_relations', no_review)

    async def exercise():
        options = dict(scope='user:test', language='en', read_cache=read, write_cache=write)
        with pytest.raises(ValueError, match='graph_process_unavailable'):
            await graph_client.from_pages(pages, **options, request_id='first')
        graph = await graph_client.from_pages(pages, **options, request_id='resume')
        assert {e['name'] for e in graph['entities']} == {row.split('`')[1] for row in rows}
        assert all(e['source_ids'] == [source_id] for e in graph['entities'])
        assert calls == [region['text'].strip(), header + ''.join(rows[:2]),
                         (header + ''.join(rows[2:])).strip(), (header + ''.join(rows[2:])).strip()]
        assert await graph_client.from_pages(pages, **options, request_id='repeat') == graph
        assert len(calls) == 4

    asyncio.run(exercise())


def test_graph_empty_object_is_saved_as_no_entities_and_reused(monkeypatch):
    pages = {0: {'regions': [{'kind': 'heading', 'bbox': None, 'text': 'C Hyperparameters'}]}}
    cache, calls = {}, []
    monkeypatch.setenv('LIBRARY_GRAPH_URL', 'http://unused')
    monkeypatch.setenv('LIBRARY_SEMANTIC_TOKEN', 'test-token')

    async def generate(*args, **kwargs):
        calls.append(json.loads(args[3]))
        return {}

    async def read(key):
        return cache.get(key)

    async def write(key, value):
        cache[key] = value

    monkeypatch.setattr(graph_client, 'generate', generate)

    async def exercise():
        for _ in range(2):
            result = await graph_client.from_pages(pages, scope='user:test', language='en',
                read_cache=read, write_cache=write)
            assert result == {'entities': [], 'relations': []}
        assert len(calls) == 1 and len(cache) == 1

    asyncio.run(exercise())


@pytest.mark.parametrize('status', ['completed', 'failed'])
def test_graph_idempotent_submission_reads_saved_task_detail(status):
    import httpx

    calls = []

    def handle(request):
        calls.append((request.method, request.url.path))
        result = {'id': 'saved-task', 'status': status}
        if request.method == 'GET':
            result.update({'text': '{}'} if status == 'completed' else {'error': 'graph_output_truncated'})
        return httpx.Response(200, json=result)

    async def exercise():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handle), base_url='http://graph') as client:
            if status == 'completed':
                assert await graph_client.generate(client, 'user:test', 'system', 'prompt') == {}
            else:
                with pytest.raises(ValueError, match='^graph_output_truncated$'):
                    await graph_client.generate(client, 'user:test', 'system', 'prompt')
        assert calls[:2] == [('POST', '/tasks'), ('GET', '/tasks/saved-task')]

    asyncio.run(exercise())
