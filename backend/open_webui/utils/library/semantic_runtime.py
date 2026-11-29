"""On-demand local multilingual retrieval, independent of chat model billing.

Embedding/normalization reuses HippoRAG's TransformersEmbeddingModel adapter;
overlapping document windows and max rerank aggregation reuse LightRAG's
rerank.py. Both upstream projects are MIT licensed. The service only accepts
text supplied by the owner-scoped Library service and never opens a user's PDF.
"""

import asyncio
from collections import OrderedDict, deque
from concurrent.futures import ThreadPoolExecutor
from contextlib import asynccontextmanager, suppress
import fcntl
import gc
import hashlib
import json
import multiprocessing
import os
from pathlib import Path
import secrets
import time

try:
    from .embedding_profiles import BGE, EMBEDDING_PROFILES, QWEN
    from .gpu_device import PHYSICAL_GPU_INDEX, bind_physical_gpu
except ImportError:
    # Keep the existing direct script launcher working.
    from embedding_profiles import BGE, EMBEDDING_PROFILES, QWEN
    from gpu_device import PHYSICAL_GPU_INDEX, bind_physical_gpu

MEMORY_BYTES = int(os.environ.get("LIBRARY_SEMANTIC_MEMORY_MIB", "18432")) * 1024**2
# The query encoder stays warm between questions (cold start ~4.8 s); the reranker keeps the short budget.
EMBED_IDLE_SECONDS = int(os.environ.get("LIBRARY_SEMANTIC_EMBED_IDLE_SECONDS", "1200"))
DIMENSION = BGE.dimension
WINDOW_TOKENS = 1024
MODELS = {
    "embed": {
        "model_id": "BAAI/bge-m3",
        "revision": "5617a9f61b028005a4858fdac845db406aefb181",
        "license": "MIT",
        "weight": "pytorch_model.bin",
        "sha256": "b5e0ce3470abf5ef3831aa1bd5553b486803e83251590ab7ff35a117cf6aad38",
    },
    "rerank": {
        "model_id": "BAAI/bge-reranker-v2-m3",
        "revision": "953dc6f6f85a1b2dbfca4c34a2796e7dde08d41e",
        "license": "Apache-2.0",
        "weight": "model.safetensors",
        "sha256": "d9e3e081faff1eefb84019509b2f5558fd74c1a05a2c7db22f74174fcedb5286",
    },
}


def model_path(root: Path, kind: str, profile=BGE) -> Path:
    model_id, revision = ((profile.model_id, profile.revision) if kind == "embed"
                          else (MODELS[kind]["model_id"], MODELS[kind]["revision"]))
    return root / model_id.replace("/", "--") / revision


def model_installed(root, kind, profile):
    path = model_path(root, kind, profile)
    if kind == "embed" and profile == QWEN:
        index = path / "model.safetensors.index.json"
        if not index.is_file():
            return False
        shards = set(json.loads(index.read_text())["weight_map"].values())
        return bool(shards) and all((path / shard).is_file() for shard in shards)
    marker = path / ".verified.json"
    return marker.is_file() and json.loads(marker.read_text()) == MODELS[kind]


def download_models(root: Path):
    """An explicit setup command, never called by a request or app startup."""
    from huggingface_hub import snapshot_download

    for kind, config in MODELS.items():
        target = model_path(root, kind)
        marker = target / ".verified.json"
        if marker.is_file() and json.loads(marker.read_text()) == config:
            with (target / config["weight"]).open("rb") as source:
                if hashlib.file_digest(source, "sha256").hexdigest() == config["sha256"]:
                    continue
        snapshot_download(config["model_id"], revision=config["revision"],
            local_dir=target, allow_patterns=["*.json", "*.model", config["weight"], "README.md", "LICENSE*"],
            ignore_patterns=["onnx/*"])
        with (target / config["weight"]).open("rb") as source:
            if hashlib.file_digest(source, "sha256").hexdigest() != config["sha256"]:
                raise ValueError("retrieval_model_checksum_mismatch")
        marker.write_text(json.dumps(config), encoding="utf-8")


def token_windows(texts, tokenizer, max_tokens=WINDOW_TOKENS - 2, overlap=32):
    """LightRAG overlapping windows, using this model's actual tokenizer."""
    if max_tokens < 1 or overlap < 0:
        raise ValueError("invalid_retrieval_window")
    overlap = min(overlap, max_tokens // 2)
    chunks, indices = [], []
    for index, text in enumerate(texts):
        tokens = tokenizer.encode(text, add_special_tokens=False)
        if len(tokens) <= max_tokens:
            chunks.append(text)
            indices.append(index)
            continue
        start = 0
        while start < len(tokens):
            end = min(start + max_tokens, len(tokens))
            chunks.append(tokenizer.decode(tokens[start:end], skip_special_tokens=True))
            indices.append(index)
            if end == len(tokens):
                break
            start = end - overlap
    return chunks, indices


def aggregate_rerank(scores, indices, count):
    """LightRAG's max-score reduction from windows back to source documents."""
    reduced = [float("-inf")] * count
    for score, index in zip(scores, indices, strict=True):
        reduced[index] = max(reduced[index], float(score))
    return reduced


def expired_models(runtime):
    now = time.monotonic()
    return [kind for kind in runtime.models
            if now - runtime.used.get(kind, 0) >= runtime.keep.get(kind, runtime.idle_seconds)]


class QwenEncoder:
    def __init__(self, path):
        import torch
        from transformers import AutoModel, AutoTokenizer

        self.tokenizer = AutoTokenizer.from_pretrained(path, padding_side="left", local_files_only=True)
        self.model = AutoModel.from_pretrained(path, torch_dtype=torch.bfloat16,
            attn_implementation="sdpa", local_files_only=True).to("cuda:0").eval()

    def encode(self, chunks, *, batch_size, **_):
        import numpy as np
        import torch

        encoded = self.tokenizer(chunks, truncation=True, max_length=WINDOW_TOKENS,
                                 return_attention_mask=False)["input_ids"]
        ordered = sorted(range(len(encoded)), key=lambda index: len(encoded[index]), reverse=True)
        merged = np.empty((len(encoded), QWEN.dimension), dtype=np.float32)
        # Expand short batches within the same padded-token budget as the full windows.
        token_budget = batch_size * WINDOW_TOKENS
        max_batch_size = batch_size * 4
        start = 0
        while start < len(ordered):
            longest = len(encoded[ordered[start]])
            size = min(max_batch_size, token_budget // longest) if longest else max_batch_size
            indices = ordered[start:start + size]
            tokens = self.tokenizer.pad({"input_ids": [encoded[index] for index in indices]},
                                        return_attention_mask=True, return_tensors="pt").to("cuda:0")
            hidden = self.model(**tokens, use_cache=False).last_hidden_state[:, -1, :]
            outputs = torch.nn.functional.normalize(hidden.float(), dim=-1).cpu().numpy()
            merged[indices] = outputs
            start += size
        return merged


class RetrievalRuntime:
    def __init__(self, models_root: Path, *, idle_seconds: int = 60, embed_idle_seconds: int = EMBED_IDLE_SECONDS,
                 profile=BGE):
        self.models_root = models_root
        self.profile = profile
        self.idle_seconds = max(1, idle_seconds)
        self.keep = {"embed": max(self.idle_seconds, embed_idle_seconds), "rerank": self.idle_seconds}
        self.models = {}
        self.used = {}
        self.last_used = 0.0
        self.gpu_lock = None

    def _load(self, kind):
        import torch
        self.last_used = self.used[kind] = time.monotonic()
        if kind in self.models:
            return self.models[kind]
        path = model_path(self.models_root, kind, self.profile)
        if not model_installed(self.models_root, kind, self.profile):
            raise ValueError("retrieval_model_not_installed")
        if not torch.cuda.is_available() or torch.cuda.device_count() != 1:
            raise ValueError("retrieval_cuda_unavailable")
        if self.gpu_lock is None:
            self.models_root.mkdir(parents=True, exist_ok=True)
            lock_name = ".retrieval-qwen-gpu0.lock" if self.profile == QWEN else ".retrieval-gpu0.lock"
            lock = (self.models_root / lock_name).open("a")
            try:
                fcntl.flock(lock.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                lock.close()
                raise ValueError("retrieval_gpu_busy") from None
            self.gpu_lock = lock
            torch.cuda.set_device(0)
            total = torch.cuda.get_device_properties(0).total_memory
            torch.cuda.set_per_process_memory_fraction(min(1.0, MEMORY_BYTES / total), 0)
            torch.set_num_threads(4)
        try:
            if kind == "embed" and self.profile == QWEN:
                model = QwenEncoder(path)
            elif kind == "embed":
                from sentence_transformers import SentenceTransformer
                model = SentenceTransformer(str(path), device="cuda:0", local_files_only=True,
                    model_kwargs={"torch_dtype": torch.float16})
                model.max_seq_length = WINDOW_TOKENS
            else:
                from sentence_transformers import CrossEncoder
                model = CrossEncoder(str(path), device="cuda:0", max_length=WINDOW_TOKENS,
                    local_files_only=True, automodel_args={"torch_dtype": torch.float16})
            self.models[kind] = model
            return model
        except BaseException:
            if not self.models:
                self.unload()
            raise

    def embed(self, texts, instruction=None):
        import numpy as np
        import torch

        model = self._load("embed")
        try:
            prompt = f"Instruct: {instruction}\nQuery: " if instruction and self.profile == QWEN else ""
            prompt_length = len(model.tokenizer.encode(prompt, add_special_tokens=False)) if prompt else 0
            max_tokens = WINDOW_TOKENS - (4 if self.profile == QWEN else 2) - prompt_length
            chunks, indices = token_windows(texts, model.tokenizer, max_tokens=max_tokens)
            with torch.inference_mode():
                vectors = model.encode([prompt + chunk for chunk in chunks], batch_size=4, normalize_embeddings=True,
                    convert_to_numpy=True, show_progress_bar=False)
            # A long original block retains one stable vector; all of its windows
            # contribute instead of silently discarding text after the model limit.
            merged = np.zeros((len(texts), self.profile.dimension), dtype=np.float32)
            for vector, index in zip(vectors, indices, strict=True):
                merged[index] += vector
            norms = np.linalg.norm(merged, axis=1, keepdims=True)
            if not np.isfinite(merged).all() or np.any(norms == 0):
                raise ValueError("invalid_embedding_result")
            merged /= norms
            return {"model_id": self.profile.model_id, "revision": self.profile.revision,
                    "dimension": self.profile.dimension, "vectors": merged.tolist()}
        finally:
            self.last_used = self.used["embed"] = time.monotonic()

    def rerank(self, query, texts):
        import numpy as np
        import torch

        model = self._load("rerank")
        try:
            query_tokens = model.tokenizer.encode(query, add_special_tokens=False)
            # Each query and passage pair must fit the cross-encoder window.
            if len(query_tokens) + 4 >= WINDOW_TOKENS:
                raise ValueError("retrieval_query_too_long")
            windows, indices = token_windows(texts, model.tokenizer,
                max_tokens=WINDOW_TOKENS - len(query_tokens) - 4)
            with torch.inference_mode():
                scores = model.predict([[query, text] for text in windows], batch_size=4,
                    show_progress_bar=False, activation_fct=torch.nn.Sigmoid())
            scores = np.asarray(scores).reshape(-1)
            if not np.isfinite(scores).all():
                raise ValueError("invalid_reranking_result")
            return {"model_id": MODELS["rerank"]["model_id"], "revision": MODELS["rerank"]["revision"],
                    "scores": aggregate_rerank(scores, indices, len(texts))}
        finally:
            self.last_used = self.used["rerank"] = time.monotonic()

    def unload(self, *, only_if_idle=False):
        released = expired_models(self) if only_if_idle else list(self.models)
        if only_if_idle and not released and (self.models or time.monotonic() - self.last_used < self.idle_seconds):
            return False
        if not self.models and self.gpu_lock is None:
            return False
        import torch
        for kind in released:
            self.models.pop(kind, None)
        gc.collect()
        if torch.cuda.is_initialized():
            torch.cuda.synchronize(0)
            torch.cuda.empty_cache()
        if not self.models and self.gpu_lock is not None:
            self.gpu_lock.close()
            self.gpu_lock = None
        return True

    def expire(self):
        return self.unload(only_if_idle=True)


def _runtime_process(connection, models_root, idle_seconds=60, embed_idle_seconds=EMBED_IDLE_SECONDS, profile=BGE):
    runtime = RetrievalRuntime(Path(models_root), idle_seconds=idle_seconds, embed_idle_seconds=embed_idle_seconds,
                               profile=profile)
    try:
        while True:
            kind, arguments = connection.recv()
            try:
                result = getattr(runtime, kind)(*arguments)
                connection.send({"result": result, "loaded": list(runtime.models)})
            except Exception as error:
                # Never send source text, prompts, paths, or model internals to
                # the caller. The persisted Library task exposes a stable code.
                code = str(error) if isinstance(error, ValueError) else "retrieval_inference_failed"
                connection.send({"error": code, "loaded": list(runtime.models)})
    except (EOFError, BrokenPipeError):
        pass
    finally:
        runtime.unload()
        connection.close()


class RetrievalProcess:
    """Keep HTTP lightweight; end the CUDA process after the idle interval."""

    def __init__(self, models_root: Path, *, idle_seconds: int = 60, embed_idle_seconds: int = EMBED_IDLE_SECONDS,
                 profile=BGE):
        self.models_root = models_root
        self.profile = profile
        self.idle_seconds = max(1, idle_seconds)
        self.keep = {"embed": max(self.idle_seconds, embed_idle_seconds), "rerank": self.idle_seconds}
        self.models = {}
        self.used = {}
        self.last_used = 0.0
        self.process = None
        self.connection = None

    def _call(self, kind, *args):
        inference = kind in self.keep
        if inference:
            self.last_used = time.monotonic()
        if self.process is None or not self.process.is_alive():
            self.unload()
            context = multiprocessing.get_context("spawn")
            parent, child = context.Pipe()
            self.process = context.Process(target=_runtime_process,
                args=(child, str(self.models_root), self.idle_seconds, self.keep["embed"], self.profile),
                daemon=True, name="library-gpu-retrieval")
            self.process.start()
            child.close()
            self.connection = parent
        try:
            self.connection.send((kind, args))
            if not self.connection.poll(180):
                raise ValueError("retrieval_inference_timeout")
            response = self.connection.recv()
            self.models = dict.fromkeys(response.get("loaded", []))
            if response.get("error"):
                raise ValueError(response["error"])
            return response["result"]
        except (EOFError, BrokenPipeError, OSError):
            self.unload()
            raise ValueError("retrieval_process_unavailable") from None
        except ValueError:
            self.unload()
            raise
        finally:
            if inference:
                self.last_used = self.used[kind] = time.monotonic()

    def embed(self, texts, instruction=None):
        return self._call("embed", texts, instruction)

    def rerank(self, query, texts):
        return self._call("rerank", query, texts)

    def unload(self, *, only_if_idle=False):
        if only_if_idle and time.monotonic() - self.last_used < self.idle_seconds:
            return False
        if self.process is None:
            return False
        if only_if_idle:
            expired = expired_models(self)
            if len(expired) < len(self.models):
                # A warm query encoder keeps the process; only the idle reranker is released.
                try:
                    return bool(expired) and self._call("expire")
                except ValueError:
                    return True
        if self.connection is not None:
            self.connection.close()
            self.connection = None
        # The single executor guarantees this is between requests. Closing the
        # pipe gives the child a normal exit; terminate is just a bounded fallback.
        self.process.join(timeout=3)
        if self.process.is_alive():
            self.process.terminate()
            self.process.join(timeout=3)
        if self.process.is_alive():
            self.process.kill()
            self.process.join(timeout=3)
        self.process.close()
        self.process = None
        self.models = {}
        return True


class RetrievalQueue:
    def __init__(self, *, max_per_scope=64):
        self.scopes = OrderedDict()
        self.ready = asyncio.Event()
        self.max_per_scope = max_per_scope

    async def enqueue(self, scope, action, queue_seconds):
        jobs = self.scopes.setdefault(scope, deque())
        if len(jobs) >= self.max_per_scope:
            raise ValueError("retrieval_queue_full")
        started = asyncio.Event()
        result = asyncio.get_running_loop().create_future()
        jobs.append((action, started, result))
        self.ready.set()
        try:
            await asyncio.wait_for(started.wait(), queue_seconds)
        except TimeoutError:
            result.cancel()
            raise ValueError("retrieval_queue_timeout") from None
        except asyncio.CancelledError:
            result.cancel()
            raise
        try:
            return await result
        except asyncio.CancelledError:
            result.cancel()
            raise

    async def run(self):
        while True:
            await self.ready.wait()
            scope, jobs = self.scopes.popitem(last=False)
            action, started, result = jobs.popleft()
            if jobs:
                self.scopes[scope] = jobs
            if not self.scopes:
                self.ready.clear()
            if result.cancelled():
                continue
            started.set()
            try:
                value = await action()
            except Exception as error:
                if not result.done():
                    result.set_exception(error)
            else:
                if not result.done():
                    result.set_result(value)
            if scope in self.scopes:
                self.scopes.move_to_end(scope)


def create_app(runtime: RetrievalRuntime, token: str, *, rerank_url=None, queue_seconds=120, gpu_uuid=None):
    from fastapi import Depends, FastAPI, Header, HTTPException, Response
    import httpx
    from pydantic import BaseModel, Field

    if not token:
        raise ValueError("retrieval_token_required")
    executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="library-retrieval")
    queue = RetrievalQueue()

    async def submit(function, *args, **kwargs):
        # A cancelled HTTP request cannot cancel synchronous CUDA work. Its job
        # stays in this one queue until completion, keeping memory use bounded.
        task = executor.submit(function, *args, **kwargs)
        return await asyncio.shield(asyncio.wrap_future(task))

    async def expire():
        while True:
            await asyncio.sleep(min(10, runtime.idle_seconds))
            await submit(runtime.unload, only_if_idle=True)

    @asynccontextmanager
    async def lifespan(app):
        timer = asyncio.create_task(expire())
        worker = asyncio.create_task(queue.run())
        reranker = httpx.AsyncClient(timeout=httpx.Timeout(305, connect=3), trust_env=False) if rerank_url else None
        app.state.reranker = reranker
        try:
            yield
        finally:
            timer.cancel()
            worker.cancel()
            with suppress(asyncio.CancelledError):
                await timer
            with suppress(asyncio.CancelledError):
                await worker
            if reranker is not None:
                await reranker.aclose()
            await submit(runtime.unload)
            executor.shutdown(wait=True)

    app = FastAPI(lifespan=lifespan, docs_url=None, redoc_url=None)

    async def authorize(authorization: str = Header(default="")):
        if not secrets.compare_digest(authorization, f"Bearer {token}"):
            raise HTTPException(401, "Unauthorized")

    class Texts(BaseModel):
        texts: list[str] = Field(min_length=1, max_length=64)

    class EmbeddingTexts(Texts):
        instruction: str | None = Field(None, max_length=400)

    class QueryTexts(Texts):
        query: str = Field(min_length=1, max_length=2000)

    async def execute(kind, payload, scope, outgoing):
        if any(not text.strip() or len(text) > 16000 for text in payload.texts):
            raise HTTPException(422, "invalid_retrieval_text")
        if kind == "rerank" and rerank_url:
            # The upstream reranker owns its GPU queue. A proxy wait cannot block Qwen.
            try:
                response = await app.state.reranker.post(f"{rerank_url.rstrip('/')}/rerank",
                    headers={"Authorization": f"Bearer {token}", "X-Library-Scope": scope},
                    json={"query": payload.query, "texts": payload.texts})
                response.raise_for_status()
                if timing := response.headers.get("Server-Timing"):
                    outgoing.headers["Server-Timing"] = timing
                return response.json()
            except httpx.HTTPError:
                raise HTTPException(503, "retrieval_rerank_upstream_unavailable") from None

        queued_at = time.monotonic()

        async def infer():
            started_at = time.monotonic()
            temperature = "warm" if kind in runtime.models else "cold"
            if kind == "embed":
                args = (payload.texts, payload.instruction) if payload.instruction else (payload.texts,)
                result = await submit(runtime.embed, *args)
            else:
                result = await submit(runtime.rerank, payload.query, payload.texts)
            queue_ms = (started_at - queued_at) * 1000
            inference_ms = (time.monotonic() - started_at) * 1000
            outgoing.headers["Server-Timing"] = (
                f'queue;dur={queue_ms:.1f}, inference;dur={inference_ms:.1f};desc="{temperature}"'
            )
            return result

        try:
            return await queue.enqueue(scope, infer, queue_seconds)
        except ValueError as error:
            code = str(error)
            raise HTTPException(429 if code.startswith("retrieval_queue_") else 503, code) from None

    @app.get("/health")
    async def health():
        profile = runtime.profile
        models = {"embed": {"model_id": profile.model_id, "revision": profile.revision,
                            "license": "Apache-2.0" if profile == QWEN else "MIT",
                            "dimension": profile.dimension},
                  "rerank": {key: MODELS["rerank"][key] for key in ("model_id", "revision", "license")}}
        return {"status": "ready", "loaded": list(runtime.models), "device": "cuda:0",
                "physical_gpu_index": PHYSICAL_GPU_INDEX if gpu_uuid else None, "gpu_uuid": gpu_uuid,
                "memory_budget_bytes": MEMORY_BYTES, "models": models, "rerank_proxied": bool(rerank_url),
                "installed": {kind: model_installed(runtime.models_root, kind, profile) for kind in MODELS}}

    @app.post("/embed", dependencies=[Depends(authorize)])
    async def embed(payload: EmbeddingTexts, response: Response,
                    x_library_scope: str = Header(default="default", max_length=160)):
        return await execute("embed", payload, x_library_scope, response)

    @app.post("/rerank", dependencies=[Depends(authorize)])
    async def rerank(payload: QueryTexts, response: Response,
                      x_library_scope: str = Header(default="default", max_length=160)):
        return await execute("rerank", payload, x_library_scope, response)

    return app


if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser()
    parser.add_argument("command", choices=("download", "serve"))
    parser.add_argument("--models-root", required=True, type=Path)
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", default=5176, type=int)
    parser.add_argument("--idle-seconds", default=60, type=int)
    parser.add_argument("--embed-idle-seconds", default=EMBED_IDLE_SECONDS, type=int)
    parser.add_argument("--embed-profile", default="bge-m3", choices=EMBEDDING_PROFILES)
    parser.add_argument("--rerank-url")
    args = parser.parse_args()
    if args.command == "download":
        download_models(args.models_root)
    else:
        import uvicorn
        gpu_uuid = bind_physical_gpu()
        runtime = RetrievalProcess(args.models_root, idle_seconds=args.idle_seconds,
                                   embed_idle_seconds=args.embed_idle_seconds,
                                   profile=EMBEDDING_PROFILES[args.embed_profile])
        uvicorn.run(create_app(runtime, os.environ.get("LIBRARY_SEMANTIC_TOKEN", ""), rerank_url=args.rerank_url,
                               gpu_uuid=gpu_uuid),
                    host=args.host, port=args.port, access_log=False)
