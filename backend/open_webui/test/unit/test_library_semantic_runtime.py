"""Local retrieval contract tests; these never download or load a GPU model."""

import asyncio
from pathlib import Path

from fastapi.testclient import TestClient
import httpx
import pytest

from open_webui.utils.library import gpu_device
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


def test_physical_gpu_zero_is_selected_by_uuid(monkeypatch):
    uuid = "GPU-4592c709-0981-ca93-9e3e-2e244c0adc61"

    def read_uuid(command, *, text):
        assert command == ["nvidia-smi", "--id=0", "--query-gpu=uuid", "--format=csv,noheader"]
        assert text
        return f"{uuid}\n"

    monkeypatch.setenv("CUDA_VISIBLE_DEVICES", "1")
    monkeypatch.setattr(gpu_device.subprocess, "check_output", read_uuid)
    assert gpu_device.bind_physical_gpu() == uuid
    assert gpu_device.os.environ["CUDA_VISIBLE_DEVICES"] == uuid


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
        assert response.headers["Server-Timing"].startswith("queue;dur=")
        assert response.headers["Server-Timing"].endswith('desc="cold"')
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


@pytest.mark.asyncio
async def test_waiting_for_the_reranker_does_not_block_embeddings(monkeypatch):
    runtime = RetrievalRuntime(Path("/unused"))
    runtime.embed = lambda texts: {"vectors": [[1.0] for _ in texts]}
    upstream_entered = asyncio.Event()
    upstream_release = asyncio.Event()
    upstream_requests = []
    client_class = httpx.AsyncClient

    async def rerank(request):
        upstream_requests.append(request)
        upstream_entered.set()
        await upstream_release.wait()
        return httpx.Response(200, json={"scores": [0.9]},
                              headers={"Server-Timing": 'queue;dur=30, inference;dur=10;desc="warm"'})

    def proxy_client(**kwargs):
        return client_class(transport=httpx.MockTransport(rerank), **kwargs)

    monkeypatch.setattr(httpx, "AsyncClient", proxy_client)
    app = create_app(runtime, "test-library-token", rerank_url="http://reranker")
    headers = {"Authorization": "Bearer test-library-token", "X-Library-Scope": "group:a"}
    async with app.router.lifespan_context(app):
        async with client_class(transport=httpx.ASGITransport(app=app), base_url="http://encoder", headers=headers) as client:
            pending = asyncio.create_task(client.post("/rerank", json={"query": "query", "texts": ["document"]}))
            try:
                await asyncio.wait_for(upstream_entered.wait(), 2)
                result = await asyncio.wait_for(client.post("/embed", json={"texts": ["query"]}), 2)
                assert result.status_code == 200 and result.json()["vectors"] == [[1.0]]
                assert not pending.done()
                assert upstream_requests[0].headers["X-Library-Scope"] == "group:a"
            finally:
                upstream_release.set()
                reranked = await pending
            assert reranked.status_code == 200 and reranked.json()["scores"] == [0.9]
            assert reranked.headers["Server-Timing"] == 'queue;dur=30, inference;dur=10;desc="warm"'
