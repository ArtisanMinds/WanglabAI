"""Local retrieval contract tests; these never download or load a GPU model."""

import asyncio
from pathlib import Path

from fastapi.testclient import TestClient
import pytest

from open_webui.utils.library.semantic_runtime import (
    RetrievalQueue, RetrievalRuntime, aggregate_rerank, create_app, token_windows,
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


@pytest.mark.asyncio
async def test_queue_round_robins_scopes_and_drops_expired_work():
    queue = RetrievalQueue()
    entered, release = asyncio.Event(), asyncio.Event()
    order = []

    async def infer(name):
        order.append(name)
        if name == "a1":
            entered.set()
            await release.wait()
        return name

    worker = asyncio.create_task(queue.run())
    try:
        first = asyncio.create_task(queue.enqueue("group:a", lambda: infer("a1"), 0.1))
        await entered.wait()
        second = asyncio.create_task(queue.enqueue("group:a", lambda: infer("a2"), 5))
        third = asyncio.create_task(queue.enqueue("group:a", lambda: infer("a3"), 5))
        fourth = asyncio.create_task(queue.enqueue("group:b", lambda: infer("b1"), 5))
        with pytest.raises(ValueError, match="retrieval_queue_timeout"):
            await queue.enqueue("user:independent", lambda: infer("expired"), 0.01)
        assert order == ["a1"]
        release.set()
        assert await asyncio.gather(first, second, third, fourth) == ["a1", "a2", "a3", "b1"]
        assert order == ["a1", "b1", "a2", "a3"]
    finally:
        worker.cancel()
        with pytest.raises(asyncio.CancelledError):
            await worker


def test_query_instruction_forwarded_to_qwen_and_housekeeping_uses_profile():
    from open_webui.utils.library.embedding_profiles import QWEN

    runtime = RetrievalRuntime(Path("/unused"), profile=QWEN)
    calls = []
    runtime.embed = lambda texts, instruction: calls.append((texts, instruction)) or {"vectors": []}
    with TestClient(create_app(runtime, "test-library-token", rerank_url="http://local-reranker")) as client:
        result = client.post("/embed", json={"texts": ["question"], "instruction": QWEN.query_instruction},
            headers={"Authorization": "Bearer test-library-token", "X-Library-Scope": "group:a"})
        assert result.status_code == 200
        assert calls == [(["question"], QWEN.query_instruction)]
        assert client.get("/health").json()["models"]["embed"]["dimension"] == 2560
        assert client.get("/health").json()["rerank_proxied"] is True
