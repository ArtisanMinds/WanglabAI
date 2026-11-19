"""Local retrieval contract tests; these never download or load a GPU model."""

from pathlib import Path

from fastapi.testclient import TestClient

from open_webui.utils.library.semantic_runtime import (
    RetrievalRuntime, aggregate_rerank, create_app, token_windows,
)


class CharacterTokenizer:
    def encode(self, text, **kwargs):
        return list(text)

    def decode(self, tokens, **kwargs):
        return "".join(tokens)


def test_long_paragraph_windows_include_tail_and_retain_source_mapping():
    texts = ["short", "0123456789abcdefghijklmnopqrstuvwxyz", "最后一段"]
    chunks, indices = token_windows(texts, CharacterTokenizer(), max_tokens=10, overlap=2)
    assert chunks[0] == "short" and chunks[-1] == "最后一段"
    assert all(len(chunk) <= 10 for chunk in chunks)
    long_chunks = [chunk for chunk, index in zip(chunks, indices) if index == 1]
    assert long_chunks[0] + "".join(chunk[2:] for chunk in long_chunks[1:]) == texts[1]
    assert indices == [0, 1, 1, 1, 1, 1, 2]


def test_rerank_preserves_evidence_in_later_windows():
    assert aggregate_rerank([0.1, 0.05, 0.95, 0.3], [0, 1, 1, 2], 3) == [0.1, 0.95, 0.3]


def test_worker_health_does_not_load_and_auth_precedes_inference():
    runtime = RetrievalRuntime(Path("/unused"))
    calls = []

    def embed(texts):
        calls.append(texts)
        return {"vectors": [[1.0] for _ in texts]}

    runtime.embed = embed
    with TestClient(create_app(runtime, "test-library-token")) as client:
        assert client.get("/health").json()["loaded"] == []
        assert client.post("/embed", json={"texts": ["text"]}).status_code == 401
        assert calls == []
        headers = {"Authorization": "Bearer test-library-token"}
        response = client.post("/embed", json={"texts": ["text"]}, headers=headers)
        assert response.status_code == 200 and response.json()["vectors"] == [[1.0]]
        assert client.post("/embed", json={"texts": [" "]}, headers=headers).status_code == 422
        assert client.post("/embed", json={"texts": ["x"] * 65}, headers=headers).status_code == 422
        assert calls == [["text"]]


def test_query_encoder_stays_warm_while_idle_reranker_is_released(monkeypatch):
    import sys
    import time
    from types import SimpleNamespace

    from open_webui.utils.library import semantic_runtime

    monkeypatch.setitem(sys.modules, "torch", SimpleNamespace(cuda=SimpleNamespace(is_initialized=lambda: False)))
    runtime = RetrievalRuntime(Path("/unused"), idle_seconds=60, embed_idle_seconds=1200)
    released = []
    runtime.gpu_lock = SimpleNamespace(close=lambda: released.append("lock"))
    now = time.monotonic()
    runtime.models = {"embed": object(), "rerank": object()}
    runtime.used = {"embed": now - 300, "rerank": now - 300}
    runtime.last_used = now - 300
    assert runtime.expire() and list(runtime.models) == ["embed"] and released == []
    assert not runtime.expire()
    runtime.used["embed"] = runtime.last_used = now - 1300
    assert runtime.expire() and runtime.models == {} and released == ["lock"]

    process = semantic_runtime.RetrievalProcess(Path("/unused"), idle_seconds=60, embed_idle_seconds=1200)
    calls = []
    process.process = SimpleNamespace()
    process.models = {"embed": None, "rerank": None}
    process.used = {"embed": now - 300, "rerank": now - 300}
    process.last_used = now - 300

    def call(kind, *args):
        calls.append(kind)
        process.models = {"embed": None}
        return True

    process._call = call
    assert process.unload(only_if_idle=True) and calls == ["expire"]
    assert not process.unload(only_if_idle=True) and calls == ["expire"]
