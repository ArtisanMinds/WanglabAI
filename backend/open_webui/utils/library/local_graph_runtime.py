"""Bearer-authenticated task server for the pinned local graph model."""

import argparse
import asyncio
from collections import OrderedDict, deque
from contextlib import asynccontextmanager
from dataclasses import dataclass
import hashlib
import json
import multiprocessing
import os
from pathlib import Path
import secrets
import time
from uuid import uuid4

from fastapi import Depends, FastAPI, Header, HTTPException
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field

try:
    from .gpu_device import PHYSICAL_GPU_INDEX, bind_physical_gpu
except ImportError:
    from gpu_device import PHYSICAL_GPU_INDEX, bind_physical_gpu


MODEL = "Qwen/Qwen3-8B"
REVISION = "b968826d9c46dd6066d109eabc6255188de91218"
# GPU0 allows 36 GiB for the Library services. The Qwen3 embedding, reranker and layout processes
# peaked at 9,352, 1,744 and 754 MiB; this process receives the remainder floored to whole GiB.
MEMORY_BYTES = 24 * 1024**3
CONTEXT_BYTES = 512 * 1024**2
INPUT_TOKENS = 16_384
OUTPUT_TOKENS = 2_048
INFERENCE_TIMEOUT = 240


class Submission(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    key: str = Field(min_length=1, max_length=256)
    scope: str = Field(min_length=1, max_length=256)
    system: str = Field(max_length=32_000)
    prompt: str = Field(min_length=1, max_length=96_000)


@dataclass
class Task:
    id: str
    scope: str
    key: str
    fingerprint: str
    submitted: float
    submission: Submission | None
    status: str = "queued"
    text: str | None = None
    error: str | None = None
    started: float | None = None
    finished: float | None = None

    def response(self, *, detail=False):
        return {"id": self.id, "status": self.status,
                **({"text": self.text} if detail and self.text is not None else {}),
                **({"error": self.error} if detail and self.error is not None else {})}


class TaskQueue:
    """Fair per-scope queue that hands one task at a time to the batching runtime."""

    def __init__(self, runtime, *, idle_seconds=120, max_pending=64, max_per_scope=8, max_retained=256,
                 result_ttl=900, queued_ttl=1800, inference_timeout=INFERENCE_TIMEOUT, now=time.monotonic):
        self.runtime = runtime
        self.idle_seconds = idle_seconds
        self.max_pending = max_pending
        self.max_per_scope = max_per_scope
        self.max_retained = max_retained
        self.result_ttl = result_ttl
        self.queued_ttl = queued_ttl
        self.inference_timeout = inference_timeout
        self.now = now
        self.tasks = {}
        self.keys = {}
        self.pending = OrderedDict()
        self.assigned = {}
        self.last_scope = None
        self.last_used = 0.0
        self.changed = asyncio.Event()
        self.closed = False

    @property
    def queued(self):
        return sum(map(len, self.pending.values()))

    @property
    def running(self):
        return sum(task.status == "running" for task in self.assigned.values())

    def _finish(self, task, status, *, text=None, error=None):
        task.status, task.text, task.error = status, text, error
        task.finished = self.now()
        task.submission = None

    def _remove_pending(self, task):
        queue = self.pending[task.scope]
        queue.remove(task.id)
        if not queue:
            self.pending.pop(task.scope)

    def _withdraw(self, task):
        if self.assigned.pop(task.id, None) is None:
            self._remove_pending(task)
        else:
            self.runtime.cancel(task.id)

    def expire(self):
        now = self.now()
        for task in list(self.tasks.values()):
            if task.status == "queued" and now - task.submitted >= self.queued_ttl:
                self._withdraw(task)
                self._finish(task, "failed", error="graph_queue_expired")
            elif task.status == "running" and now - task.started >= self.inference_timeout:
                self._withdraw(task)
                self._finish(task, "failed", error="graph_inference_timeout")
            if task.finished is not None and now - task.finished >= self.result_ttl:
                self.tasks.pop(task.id)
                self.keys.pop((task.scope, task.key))

    def submit(self, submission):
        self.expire()
        identity = submission.scope, submission.key
        fingerprint = hashlib.sha256(submission.model_dump_json().encode()).hexdigest()
        if identity in self.keys:
            task = self.tasks[self.keys[identity]]
            if task.fingerprint != fingerprint:
                raise HTTPException(409, "graph_task_key_conflict")
            return task
        scoped = len(self.pending.get(submission.scope, ())) + sum(
            task.scope == submission.scope for task in self.assigned.values())
        if (scoped >= self.max_per_scope or self.queued >= self.max_pending
                or len(self.tasks) >= self.max_retained):
            raise HTTPException(429, "graph_queue_full", headers={"Retry-After": "2"})
        task = Task(uuid4().hex, *identity, fingerprint, self.now(), submission)
        self.tasks[task.id] = task
        self.keys[identity] = task.id
        self.pending.setdefault(task.scope, deque()).append(task.id)
        self.changed.set()
        return task

    def get(self, task_id):
        self.expire()
        task = self.tasks.get(task_id)
        if task is None:
            raise HTTPException(404, "graph_task_not_found")
        return task

    def cancel(self, task_id):
        task = self.get(task_id)
        if task.status in {"queued", "running"}:
            self._withdraw(task)
            self._finish(task, "cancelled")
        return task

    def _next(self):
        if self.last_scope in self.pending:
            self.pending.move_to_end(self.last_scope)
        scope = next(iter(self.pending))
        task = self.tasks[self.pending[scope].popleft()]
        if self.pending[scope]:
            self.pending.move_to_end(scope)
        else:
            self.pending.pop(scope)
        self.last_scope = scope
        return task

    def _apply(self, events):
        for kind, task_id, *value in events:
            task = self.assigned.get(task_id)
            if task is None:
                continue
            if kind == "running":
                task.status, task.started = "running", self.now()
                continue
            self.assigned.pop(task_id)
            if kind == "completed":
                self._finish(task, "completed", text=value[0])
            else:
                self._finish(task, "failed", error=value[0])

    async def run(self):
        try:
            while not self.closed:
                self.expire()
                if not self.pending and not self.assigned:
                    if self.runtime.active and self.now() - self.last_used >= self.idle_seconds:
                        await asyncio.to_thread(self.runtime.close)
                    self.changed.clear()
                    if not self.pending and not self.closed:
                        try:
                            await asyncio.wait_for(self.changed.wait(), timeout=1)
                        except TimeoutError:
                            pass
                    continue
                # The runtime holds at most one task it has not started, so admission follows this queue's order.
                submissions = []
                if self.pending and all(task.status == "running" for task in self.assigned.values()):
                    task = self._next()
                    self.assigned[task.id] = task
                    submission, task.submission = task.submission, None
                    submissions.append((task.id, submission.system, submission.prompt))
                    del submission
                try:
                    events = await asyncio.to_thread(self.runtime.exchange, submissions, .1)
                except Exception:
                    events = [("failed", task_id, "graph_inference_failed") for task_id in self.assigned]
                    await asyncio.to_thread(self.runtime.close)
                self._apply(events)
                self.last_used = self.now()
        finally:
            await asyncio.to_thread(self.runtime.close)

    def stop(self):
        self.closed = True
        self.changed.set()


@dataclass(eq=False)
class Row:
    id: str
    length: int
    tokens: list


class BatchScheduler:
    """Greedy decoding of admitted tasks in one batch while their projected KV cache fits the budget."""

    def __init__(self, engine, send, *, input_tokens=INPUT_TOKENS, output_tokens=OUTPUT_TOKENS):
        self.engine = engine
        self.send = send
        self.input_tokens = input_tokens
        self.output_tokens = output_tokens
        self.waiting = deque()
        self.rows = []
        self.cancelled = set()
        self.workspace_per_token = 0.0

    @property
    def busy(self):
        return bool(self.waiting or self.rows)

    def receive(self, message):
        kind, task_id, *payload = message
        if kind == "task":
            ids = self.engine.encode(*payload)
            if len(ids) > self.input_tokens:
                self.send({"id": task_id, "error": "graph_context_too_long"})
            else:
                self.waiting.append((task_id, ids))
        elif any(waiting == task_id for waiting, _ in self.waiting):
            self.waiting = deque(item for item in self.waiting if item[0] != task_id)
            self.send({"id": task_id, "error": "graph_task_cancelled"})
        elif any(row.id == task_id for row in self.rows):
            self.cancelled.add(task_id)

    def admissible(self, length):
        """Bound the cache at its widest: every row stays until the newest one reaches the output limit."""
        if not self.rows:
            return True
        engine = self.engine
        width = max(length, *(row.length for row in self.rows))
        tokens = (len(self.rows) + 1) * (width + self.output_tokens - 1)
        # Appending a step copies one layer while the previous copy is still allocated.
        cache = tokens * engine.kv_bytes * (1 + 1 / engine.layers)
        return cache + self.workspace_per_token * length <= engine.capacity

    def _retain(self, keep):
        indices = [index for index, row in enumerate(self.rows) if keep(row)]
        if len(indices) < len(self.rows):
            self.engine.keep(indices)
            self.rows = [self.rows[index] for index in indices]

    def _settle(self):
        stops = self.engine.stops
        done = [row for row in self.rows if row.tokens[-1] in stops or len(row.tokens) >= self.output_tokens]
        for row in done:
            if row.tokens[-1] not in stops:
                self.send({"id": row.id, "error": "graph_output_truncated"})
            elif text := self.engine.text(row.tokens):
                self.send({"id": row.id, "text": text})
            else:
                self.send({"id": row.id, "error": "graph_empty_output"})
        if done:
            self._retain(lambda row: row not in done)

    def step(self):
        if self.cancelled:
            for row in self.rows:
                if row.id in self.cancelled:
                    self.send({"id": row.id, "error": "graph_task_cancelled"})
            self._retain(lambda row: row.id not in self.cancelled)
            self.cancelled.clear()
        while self.waiting and self.admissible(len(self.waiting[0][1])):
            task_id, ids = self.waiting.popleft()
            self.send({"id": task_id, "status": "running"})
            if not self.engine.loaded:
                self.engine.load()
                self.send({"loaded": True})
            token, workspace = self.engine.prefill(ids)
            self.workspace_per_token = max(self.workspace_per_token, workspace / len(ids))
            self.rows.append(Row(task_id, len(ids), [token]))
        self._settle()
        if self.rows:
            tokens = self.engine.decode([row.tokens[-1] for row in self.rows])
            for row, token in zip(self.rows, tokens, strict=True):
                row.length += 1
                row.tokens.append(token)
            self._settle()


class TorchBatch:
    """Rows that share one left-padded KV cache, each with its own positions."""

    def __init__(self, torch, cache_type, model, device):
        self.torch = torch
        self.cache_type = cache_type
        self.model = model
        self.device = device
        self.cache = self.mask = self.positions = None

    def prefill(self, ids):
        """Run one prompt alone and return its first token with its cache layers."""
        torch = self.torch
        with torch.inference_mode():
            output = self.model(input_ids=torch.tensor([ids], device=self.device), past_key_values=self.cache_type(),
                                use_cache=True, logits_to_keep=1)
            return int(output.logits[0, -1].argmax()), [list(pair) for pair in output.past_key_values.to_legacy_cache()]

    def append(self, added, length):
        """Add a prefilled row, left-padding it or the existing rows to a common width."""
        torch = self.torch
        with torch.inference_mode():
            if self.cache is None:
                self.cache = self.cache_type.from_legacy_cache(tuple(map(tuple, added)))
                self.mask = torch.ones(1, length, dtype=torch.long, device=self.device)
                self.positions = torch.tensor([length], device=self.device)
                return
            rows, width = self.mask.shape
            merged = max(width, length)
            layers = [list(pair) for pair in self.cache.to_legacy_cache()]
            self.cache = None
            for layer, new in zip(layers, added, strict=True):
                for part in range(2):
                    previous, row = layer[part], new[part]
                    layer[part] = new[part] = None
                    tensor = previous.new_zeros(rows + 1, previous.shape[1], merged, previous.shape[3])
                    tensor[:rows, :, merged - width:] = previous
                    tensor[rows, :, merged - length:] = row[0]
                    layer[part] = tensor
                    del previous, row
            mask = self.mask.new_zeros(rows + 1, merged)
            mask[:rows, merged - width:] = self.mask
            mask[rows, merged - length:] = 1
            self.cache = self.cache_type.from_legacy_cache(tuple(map(tuple, layers)))
            self.mask = mask
            self.positions = torch.cat([self.positions, self.positions.new_tensor([length])])

    def decode(self, tokens):
        torch = self.torch
        with torch.inference_mode():
            mask = torch.cat([self.mask, self.mask.new_ones(len(tokens), 1)], dim=1)
            output = self.model(input_ids=torch.tensor(tokens, device=self.device)[:, None], attention_mask=mask,
                                position_ids=self.positions[:, None], past_key_values=self.cache, use_cache=True,
                                logits_to_keep=1)
            self.cache, self.mask, self.positions = output.past_key_values, mask, self.positions + 1
            return output.logits[:, -1].argmax(-1).tolist()

    def keep(self, indices):
        if not indices:
            self.cache = self.mask = self.positions = None
            return
        torch = self.torch
        with torch.inference_mode():
            index = torch.tensor(indices, device=self.device)
            positions = self.positions[index]
            start = self.mask.shape[1] - int(positions.max())
            layers = [list(pair) for pair in self.cache.to_legacy_cache()]
            self.cache = None
            for layer in layers:
                for part in range(2):
                    layer[part] = layer[part][index, :, start:]
            self.cache = self.cache_type.from_legacy_cache(tuple(map(tuple, layers)))
            self.mask, self.positions = self.mask[index, start:], positions


class CudaEngine:
    """Owns the tokenizer, the lazily loaded model and its measured memory on the bound GPU."""

    def __init__(self, torch, model_dir):
        from transformers import AutoTokenizer, GenerationConfig

        torch.set_num_threads(4)
        torch.cuda.set_device(0)
        self.budget = MEMORY_BYTES - CONTEXT_BYTES
        torch.cuda.set_per_process_memory_fraction(
            min(1.0, self.budget / torch.cuda.get_device_properties(0).total_memory), 0)
        self.torch = torch
        self.model_dir = model_dir
        self.tokenizer = AutoTokenizer.from_pretrained(model_dir, local_files_only=True)
        self.stops = frozenset(GenerationConfig.from_pretrained(model_dir, local_files_only=True).eos_token_id)
        self.batch = None

    @property
    def loaded(self):
        return self.batch is not None

    def load(self):
        from transformers import AutoModelForCausalLM, DynamicCache

        torch = self.torch
        model = AutoModelForCausalLM.from_pretrained(self.model_dir, local_files_only=True, use_safetensors=True,
            torch_dtype=torch.bfloat16, attn_implementation="sdpa").eval().to("cuda:0")
        config = model.config
        self.layers = config.num_hidden_layers
        self.kv_bytes = 2 * self.layers * config.num_key_value_heads * config.head_dim * model.dtype.itemsize
        self.capacity = self.budget - torch.cuda.memory_allocated()
        self.batch = TorchBatch(torch, DynamicCache, model, "cuda:0")

    def encode(self, system, prompt):
        messages = ([{"role": "system", "content": system}] if system else [])
        messages.append({"role": "user", "content": prompt})
        return self.tokenizer.apply_chat_template(messages, tokenize=True, add_generation_prompt=True,
                                                  enable_thinking=False)

    def text(self, tokens):
        return self.tokenizer.decode(tokens, skip_special_tokens=True).strip()

    def prefill(self, ids):
        """Return the first token and the prompt forward's peak memory beyond the cache it keeps."""
        torch = self.torch
        before = torch.cuda.memory_allocated()
        torch.cuda.reset_peak_memory_stats()
        token, added = self.batch.prefill(ids)
        workspace = torch.cuda.max_memory_allocated() - before - len(ids) * self.kv_bytes
        self.batch.append(added, len(ids))
        return token, workspace

    def decode(self, tokens):
        return self.batch.decode(tokens)

    def keep(self, indices):
        self.batch.keep(indices)


def _gpu_worker(connection, model_dir):
    failure = "graph_model_load_failed"
    try:
        import torch

        if not torch.cuda.is_available() or torch.cuda.device_count() != 1:
            connection.send({"error": "graph_cuda_unavailable"})
            return
        scheduler = BatchScheduler(CudaEngine(torch, model_dir), connection.send)
        failure = "graph_inference_failed"
        while True:
            if not scheduler.busy:
                scheduler.receive(connection.recv())
            while connection.poll():
                scheduler.receive(connection.recv())
            scheduler.step()
    except (EOFError, BrokenPipeError):
        pass
    except Exception:
        connection.send({"error": failure})
    finally:
        connection.close()


class GraphProcess:
    """One CUDA process owns the model, batches its tasks and exits when idle or on failure."""

    def __init__(self, models_root):
        self.model_dir = models_root / MODEL.replace("/", "--") / REVISION
        self.process = None
        self.connection = None
        self.loaded = False
        self.inflight = set()
        self.outbox = deque()

    @property
    def active(self):
        return self.process is not None

    def installed(self):
        try:
            index = json.loads((self.model_dir / "model.safetensors.index.json").read_text())
            shards = set(index["weight_map"].values())
            return bool(shards) and all((self.model_dir / name).is_file() for name in shards) and all(
                (self.model_dir / name).is_file() for name in ("config.json", "tokenizer.json", "tokenizer_config.json"))
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            return False

    def cancel(self, task_id):
        self.outbox.append(("cancel", task_id))

    def _start(self):
        context = multiprocessing.get_context("spawn")
        parent, child = context.Pipe()
        self.process = context.Process(target=_gpu_worker, args=(child, str(self.model_dir)),
                                       daemon=True, name="library-gpu-graph")
        self.connection = parent
        try:
            self.process.start()
        except BaseException:
            self.close()
            raise
        finally:
            child.close()

    def exchange(self, submissions, timeout):
        """Send new tasks and cancellations, then return the worker's events received within timeout."""
        if submissions and (not self.active or not self.process.is_alive()):
            self.close()
            if not self.installed():
                return [("failed", task_id, "graph_model_not_installed") for task_id, *_ in submissions]
            self._start()
        events = []
        try:
            for task_id, system, prompt in submissions:
                self.connection.send(("task", task_id, system, prompt))
                self.inflight.add(task_id)
            while self.outbox:
                self.connection.send(self.outbox.popleft())
            while self.connection.poll(timeout):
                timeout = 0
                message = self.connection.recv()
                if "id" in message:
                    task_id = message["id"]
                    if "status" in message:
                        events.append(("running", task_id))
                        continue
                    self.inflight.discard(task_id)
                    events.append(("completed", task_id, message["text"]) if "text" in message
                                  else ("failed", task_id, message["error"]))
                elif message.get("loaded"):
                    self.loaded = True
                else:
                    events.extend(("failed", task_id, message["error"]) for task_id in self.inflight)
                    self.close()
                    break
        except (EOFError, OSError):
            events.extend(("failed", task_id, "graph_process_unavailable") for task_id in self.inflight)
            self.close()
        return events

    def close(self):
        if self.connection is not None:
            self.connection.close()
            self.connection = None
        if self.process is not None:
            if self.process.pid is not None:
                self.process.join(timeout=2)
                if self.process.is_alive():
                    self.process.terminate()
                    self.process.join(timeout=3)
                if self.process.is_alive():
                    self.process.kill()
                    self.process.join()
            self.process.close()
            self.process = None
        self.inflight.clear()
        self.outbox.clear()
        self.loaded = False


def create_app(queue, token, *, gpu_uuid=None):
    if not token:
        raise ValueError("LIBRARY_SEMANTIC_TOKEN is required")

    async def authorize(authorization: str = Header(default="")):
        if not secrets.compare_digest(authorization.encode(), f"Bearer {token}".encode()):
            raise HTTPException(401, "Unauthorized", headers={"WWW-Authenticate": "Bearer"})

    @asynccontextmanager
    async def lifespan(app):
        worker = asyncio.create_task(queue.run())
        try:
            yield
        finally:
            queue.stop()
            await worker

    app = FastAPI(lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None,
                  dependencies=[Depends(authorize)])

    @app.exception_handler(RequestValidationError)
    async def invalid_submission(request, error):
        return JSONResponse({"detail": "invalid_graph_task"}, status_code=422)

    @app.get("/health")
    async def health():
        return {"status": "ok", "model": MODEL, "revision": REVISION, "loaded": queue.runtime.loaded,
                "installed": queue.runtime.installed(), "queued": queue.queued, "running": queue.running > 0,
                "batch": queue.running,
                "physical_gpu_index": PHYSICAL_GPU_INDEX if gpu_uuid else None, "gpu_uuid": gpu_uuid,
                "memory_budget_bytes": MEMORY_BYTES, "input_tokens": INPUT_TOKENS, "output_tokens": OUTPUT_TOKENS}

    @app.post("/tasks")
    async def submit(submission: Submission):
        return queue.submit(submission).response()

    @app.get("/tasks/{task_id}")
    async def task(task_id: str):
        return queue.get(task_id).response(detail=True)

    @app.delete("/tasks/{task_id}")
    async def cancel(task_id: str):
        return queue.cancel(task_id).response()

    return app


if __name__ == "__main__":
    import uvicorn

    parser = argparse.ArgumentParser()
    parser.add_argument("--models-root", required=True, type=Path)
    parser.add_argument("--host", default="172.17.0.1")
    parser.add_argument("--port", default=5179, type=int)
    parser.add_argument("--idle-seconds", default=120, type=int)
    args = parser.parse_args()
    gpu_uuid = bind_physical_gpu()
    queue = TaskQueue(GraphProcess(args.models_root), idle_seconds=max(1, args.idle_seconds))
    uvicorn.run(create_app(queue, os.environ.get("LIBRARY_SEMANTIC_TOKEN", ""), gpu_uuid=gpu_uuid),
                host=args.host, port=args.port, access_log=False)
