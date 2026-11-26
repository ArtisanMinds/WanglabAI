"""Bearer-authenticated task server for the pinned local graph model."""

import argparse
import asyncio
from collections import OrderedDict, deque
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
import hashlib
import json
import multiprocessing
import os
from pathlib import Path
import secrets
from threading import Event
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
MEMORY_BYTES = 22 * 1024**3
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
    finished: float | None = None
    cancel: Event = field(default_factory=Event)

    def response(self, *, detail=False):
        return {"id": self.id, "status": self.status,
                **({"text": self.text} if detail and self.text is not None else {}),
                **({"error": self.error} if detail and self.error is not None else {})}


class TaskQueue:
    def __init__(self, runtime, *, idle_seconds=120, max_pending=64, max_per_scope=8,
                 max_retained=256, result_ttl=900, queued_ttl=1800, now=time.monotonic):
        self.runtime = runtime
        self.idle_seconds = idle_seconds
        self.max_pending = max_pending
        self.max_per_scope = max_per_scope
        self.max_retained = max_retained
        self.result_ttl = result_ttl
        self.queued_ttl = queued_ttl
        self.now = now
        self.tasks = {}
        self.keys = {}
        self.pending = OrderedDict()
        self.running = None
        self.last_scope = None
        self.last_used = 0.0
        self.changed = asyncio.Event()
        self.closed = False

    @property
    def queued(self):
        return sum(map(len, self.pending.values()))

    def _finish(self, task, status, *, text=None, error=None):
        task.status, task.text, task.error = status, text, error
        task.finished = self.now()
        task.submission = None

    def _remove_pending(self, task):
        queue = self.pending[task.scope]
        queue.remove(task.id)
        if not queue:
            self.pending.pop(task.scope)

    def expire(self):
        now = self.now()
        for task in list(self.tasks.values()):
            if task.status == "queued" and now - task.submitted >= self.queued_ttl:
                self._remove_pending(task)
                self._finish(task, "failed", error="graph_queue_expired")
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
        scoped = len(self.pending.get(submission.scope, ()))
        if self.running is not None and self.running.scope == submission.scope:
            scoped += 1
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
        if task.status == "queued":
            self._remove_pending(task)
            self._finish(task, "cancelled")
        elif task.status == "running":
            task.cancel.set()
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

    async def run(self):
        try:
            while not self.closed:
                self.expire()
                if not self.pending:
                    if self.runtime.active and self.now() - self.last_used >= self.idle_seconds:
                        await asyncio.to_thread(self.runtime.close)
                    self.changed.clear()
                    if not self.pending and not self.closed:
                        try:
                            await asyncio.wait_for(self.changed.wait(), timeout=1)
                        except TimeoutError:
                            pass
                    continue
                task = self.running = self._next()
                task.status = "running"
                submission, task.submission = task.submission, None
                try:
                    text = await asyncio.to_thread(self.runtime.generate, submission.system, submission.prompt, task.cancel)
                    if task.status == "running":
                        self._finish(task, "completed", text=text)
                except InferenceError as error:
                    if task.status == "running":
                        self._finish(task, "failed", error=str(error))
                except Exception:
                    if task.status == "running":
                        self._finish(task, "failed", error="graph_inference_failed")
                finally:
                    self.last_used = self.now()
                    self.running = None
                    del submission
        finally:
            await asyncio.to_thread(self.runtime.close)

    def stop(self):
        self.closed = True
        if self.running is not None:
            self.running.cancel.set()
        self.changed.set()


class InferenceError(Exception):
    pass


def _gpu_worker(connection, model_dir):
    try:
        import torch
        from transformers import AutoModelForCausalLM, AutoTokenizer

        if not torch.cuda.is_available() or torch.cuda.device_count() != 1:
            connection.send({"error": "graph_cuda_unavailable"})
            return
        torch.set_num_threads(4)
        torch.cuda.set_device(0)
        total = torch.cuda.get_device_properties(0).total_memory
        allocator_budget = MEMORY_BYTES - 512 * 1024**2
        torch.cuda.set_per_process_memory_fraction(min(1.0, allocator_budget / total), 0)
        tokenizer = AutoTokenizer.from_pretrained(model_dir, local_files_only=True)
        model = None
        while True:
            system, prompt = connection.recv()
            try:
                messages = ([{"role": "system", "content": system}] if system else [])
                messages.append({"role": "user", "content": prompt})
                inputs = tokenizer.apply_chat_template(messages, tokenize=True, add_generation_prompt=True,
                    enable_thinking=False, return_tensors="pt", return_dict=True)
                length = inputs["input_ids"].shape[1]
                if length > INPUT_TOKENS:
                    connection.send({"error": "graph_context_too_long", "loaded": model is not None})
                    continue
                if model is None:
                    model = AutoModelForCausalLM.from_pretrained(model_dir, local_files_only=True,
                        use_safetensors=True, torch_dtype=torch.bfloat16, attn_implementation="sdpa")
                    model = model.eval().to("cuda:0")
                with torch.inference_mode():
                    result = model.generate(**inputs.to("cuda:0"), max_new_tokens=OUTPUT_TOKENS,
                        do_sample=False, temperature=None, top_p=None, top_k=None,
                        pad_token_id=tokenizer.pad_token_id)
                text = tokenizer.decode(result[0, length:], skip_special_tokens=True).strip()
                connection.send({"text": text, "loaded": True} if text else
                                {"error": "graph_empty_output", "loaded": True})
                del result, inputs
            except Exception:
                connection.send({"error": "graph_inference_failed"})
                return
    except (EOFError, BrokenPipeError):
        pass
    except Exception:
        connection.send({"error": "graph_model_load_failed"})
    finally:
        connection.close()


class GraphProcess:
    """One CUDA process owns the model and exits on cancellation, timeout or idleness."""

    def __init__(self, models_root):
        self.model_dir = models_root / MODEL.replace("/", "--") / REVISION
        self.process = None
        self.connection = None
        self.loaded = False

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

    def generate(self, system, prompt, cancel):
        if cancel.is_set():
            raise InferenceError("graph_task_cancelled")
        if not self.active or not self.process.is_alive():
            self.close()
            if not self.installed():
                raise InferenceError("graph_model_not_installed")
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
        deadline = time.monotonic() + INFERENCE_TIMEOUT
        try:
            self.connection.send((system, prompt))
            while not cancel.is_set() and time.monotonic() < deadline:
                if not self.connection.poll(.1):
                    continue
                response = self.connection.recv()
                self.loaded = response.get("loaded", False)
                if not response.get("error"):
                    return response["text"]
                if "loaded" not in response:
                    self.close()
                raise InferenceError(response["error"])
        except (EOFError, OSError):
            self.close()
            raise InferenceError("graph_process_unavailable") from None
        cancelled = cancel.is_set()
        self.close(stop=True)
        raise InferenceError("graph_task_cancelled" if cancelled else "graph_inference_timeout")

    def close(self, *, stop=False):
        if self.connection is not None:
            self.connection.close()
            self.connection = None
        if self.process is not None:
            if self.process.pid is not None:
                if not stop:
                    self.process.join(timeout=2)
                if self.process.is_alive():
                    self.process.terminate()
                    self.process.join(timeout=3)
                if self.process.is_alive():
                    self.process.kill()
                    self.process.join()
            self.process.close()
            self.process = None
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
                "installed": queue.runtime.installed(), "queued": queue.queued, "running": queue.running is not None,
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
