"""On-demand CUDA document layout; page images never leave the local host.

Letterboxing and box rescaling adapted from PDFMathTranslate/pdf2zh/doclayout.py
(adb34842a3fd, AGPL-3.0). The published DocLayout-YOLO weights declare Apache-2.0;
see the model cards retained beside the explicitly installed model. This runtime
does not import PDFMathTranslate or change the application's PDF engine.
"""

import asyncio
import base64
from concurrent.futures import ThreadPoolExecutor
from contextlib import asynccontextmanager, suppress
import hashlib
from importlib.metadata import version as package_version
import json
import multiprocessing
import os
from pathlib import Path
import secrets
import time

try:
    from .gpu_device import PHYSICAL_GPU_INDEX, bind_physical_gpu
except ImportError:
    from gpu_device import PHYSICAL_GPU_INDEX, bind_physical_gpu

MODEL_ID = "wybxc/DocLayout-YOLO-DocStructBench-onnx"
REVISION = "ee7c3d744e5c47c58e267044ac825f95abe69653"
WEIGHT = "doclayout_yolo_docstructbench_imgsz1024.onnx"
SHA256 = "fece9af02f618b603ff7921ccec6861d13e7e1f9830e091dfb7e8ad9311e5b21"
VERSION = "doclayout-yolo-ee7c3d7-v1"
MEMORY_BYTES = 3 * 1024**3


def install_model(root: Path):
    """Explicit setup only; HTTP requests never download model code or weights."""
    from huggingface_hub import hf_hub_download
    root.mkdir(parents=True, exist_ok=True)
    for name in ("README.md", WEIGHT):
        hf_hub_download(MODEL_ID, name, revision=REVISION, local_dir=root)
    with (root / WEIGHT).open("rb") as source:
        checksum = hashlib.file_digest(source, "sha256").hexdigest()
    if checksum != SHA256:
        raise ValueError("structure_model_checksum_mismatch")
    (root / ".verified.json").write_text(json.dumps({
        "model_id": MODEL_ID, "revision": REVISION, "sha256": checksum,
        "license": "Apache-2.0"}), encoding="utf-8")


class LayoutModel:
    def __init__(self, root):
        import ast
        import onnx
        # Importing torch first loads the CUDA/cuDNN libraries supplied by the
        # isolated runtime. The application image needs none of these packages.
        import torch
        import onnxruntime as ort

        marker = root / ".verified.json"
        if not marker.is_file():
            raise ValueError("structure_model_not_installed")
        manifest = json.loads(marker.read_text())
        if manifest.get("model_id") != MODEL_ID or manifest.get("revision") != REVISION:
            raise ValueError("structure_model_revision_mismatch")
        with (root / WEIGHT).open("rb") as source:
            if hashlib.file_digest(source, "sha256").hexdigest() != SHA256:
                raise ValueError("structure_model_checksum_mismatch")
        if (not torch.cuda.is_available() or torch.cuda.device_count() != 1
                or "CUDAExecutionProvider" not in ort.get_available_providers()):
            raise ValueError("structure_cuda_unavailable")
        torch.set_num_threads(2)
        metadata = {item.key: item.value for item in onnx.load(
            root / WEIGHT, load_external_data=False).metadata_props}
        self.names = ast.literal_eval(metadata["names"])
        self.stride = int(ast.literal_eval(metadata["stride"]))
        options = ort.SessionOptions()
        options.intra_op_num_threads = 2
        options.inter_op_num_threads = 1
        self.session = ort.InferenceSession(str(root / WEIGHT), sess_options=options,
            providers=[("CUDAExecutionProvider", {"device_id": "0", "gpu_mem_limit": str(MEMORY_BYTES),
                "arena_extend_strategy": "kSameAsRequested", "cudnn_conv_algo_search": "HEURISTIC"})])
        if self.session.get_providers()[0] != "CUDAExecutionProvider":
            raise ValueError("structure_cuda_provider_failed")
        self.onnxruntime_version = ort.__version__

    def predict(self, encoded):
        import cv2
        import numpy as np

        try:
            data = base64.b64decode(encoded, validate=True)
        except ValueError:
            raise ValueError("invalid_structure_image") from None
        image = cv2.imdecode(np.frombuffer(data, dtype=np.uint8), cv2.IMREAD_COLOR)
        if image is None or max(image.shape[:2]) > 3500:
            raise ValueError("invalid_structure_image")
        h, w = image.shape[:2]
        scale = min(1024 / h, 1024 / w)
        rh, rw = round(h * scale), round(w * scale)
        pad_w, pad_h = (1024 - rw) % self.stride, (1024 - rh) % self.stride
        top, left = pad_h // 2, pad_w // 2
        resized = cv2.resize(image, (rw, rh), interpolation=cv2.INTER_LINEAR)
        pix = cv2.copyMakeBorder(resized, top, pad_h - top, left, pad_w - left,
                                cv2.BORDER_CONSTANT, value=(114, 114, 114))
        # The published ONNX/export follows pdf2zh's OpenCV BGR input convention.
        tensor = np.expand_dims(np.transpose(pix, (2, 0, 1)), 0).astype(np.float32) / 255.0
        predictions = self.session.run(None, {self.session.get_inputs()[0].name: tensor})[0]
        detections = predictions.reshape(-1, predictions.shape[-1])
        regions = []
        for row in detections:
            if len(row) < 6 or float(row[-2]) < 0.3:
                continue
            box = (row[:4] - np.array([left, top, left, top])) / scale
            box = np.clip(box / np.array([w, h, w, h]), 0, 1)
            if box[2] <= box[0] or box[3] <= box[1]:
                continue
            label = self.names[int(row[-1])]
            regions.append({"kind": label, "bbox": [round(float(v), 6) for v in box],
                            "confidence": round(float(row[-2]), 5)})
        return regions


def _worker(connection, root):
    try:
        model = LayoutModel(Path(root))
        while True:
            images = connection.recv()
            try:
                connection.send({"pages": [model.predict(image) for image in images],
                                 "onnxruntime_version": model.onnxruntime_version})
            except Exception as error:
                connection.send({"error": str(error) if isinstance(error, ValueError)
                                 else "structure_inference_failed"})
    except (EOFError, BrokenPipeError):
        pass
    except Exception as error:
        with suppress(BrokenPipeError):
            connection.send({"error": str(error) if isinstance(error, ValueError)
                             else "structure_model_load_failed"})
    finally:
        connection.close()


class StructureProcess:
    """Reuse the CUDA session across pages; exiting the child frees its context."""
    def __init__(self, root, idle_seconds=60):
        self.root, self.idle_seconds = root, idle_seconds
        self.process = self.connection = None
        self.last_used = 0.0

    def infer(self, images):
        self.last_used = time.monotonic()
        if self.process is None or not self.process.is_alive():
            self.unload()
            context = multiprocessing.get_context("spawn")
            self.connection, child = context.Pipe()
            self.process = context.Process(target=_worker, args=(child, str(self.root)),
                                           daemon=True, name="library-gpu-structure")
            self.process.start()
            child.close()
        try:
            self.connection.send(images)
            if not self.connection.poll(180):
                raise ValueError("structure_inference_timeout")
            result = self.connection.recv()
            if result.get("error"):
                raise ValueError(result["error"])
            return {**result, "version": VERSION, "device": "cuda:0",
                    "provider": "CUDAExecutionProvider", "model_id": MODEL_ID, "revision": REVISION}
        except (EOFError, BrokenPipeError, OSError):
            self.unload()
            raise ValueError("structure_worker_unavailable") from None
        finally:
            self.last_used = time.monotonic()

    def unload(self, only_if_idle=False):
        if only_if_idle and time.monotonic() - self.last_used < self.idle_seconds:
            return
        if self.process is not None:
            self.process.terminate()
            self.process.join(5)
            if self.process.is_alive():
                self.process.kill()
                self.process.join(5)
            self.process = None
        if self.connection is not None:
            self.connection.close()
            self.connection = None


def create_app(runtime, token, *, gpu_uuid=None):
    from fastapi import Depends, FastAPI, Header, HTTPException
    from pydantic import BaseModel, Field
    if not token:
        raise ValueError("structure_token_required")
    onnxruntime_version = package_version("onnxruntime-gpu")
    executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="library-structure")

    async def submit(function, *args):
        return await asyncio.shield(asyncio.wrap_future(executor.submit(function, *args)))

    async def expire():
        while True:
            await asyncio.sleep(min(10, runtime.idle_seconds))
            await submit(runtime.unload, True)

    @asynccontextmanager
    async def lifespan(app):
        timer = asyncio.create_task(expire())
        try:
            yield
        finally:
            timer.cancel()
            with suppress(asyncio.CancelledError):
                await timer
            await submit(runtime.unload)
            executor.shutdown(wait=True)

    app = FastAPI(lifespan=lifespan, docs_url=None, redoc_url=None)

    async def authorize(authorization: str = Header(default="")):
        if not secrets.compare_digest(authorization, f"Bearer {token}"):
            raise HTTPException(401, "Unauthorized")

    class Images(BaseModel):
        images: list[str] = Field(min_length=1, max_length=4)

    @app.get("/health")
    async def health():
        return {"status": "ready", "device": "cuda:0", "version": VERSION,
                "onnxruntime_version": onnxruntime_version,
                "loaded": runtime.process is not None and runtime.process.is_alive(),
                "physical_gpu_index": PHYSICAL_GPU_INDEX if gpu_uuid else None, "gpu_uuid": gpu_uuid,
                "model_id": MODEL_ID, "revision": REVISION, "memory_budget_bytes": MEMORY_BYTES,
                "installed": (runtime.root / ".verified.json").is_file()}

    @app.post("/layout", dependencies=[Depends(authorize)])
    async def layout(payload: Images):
        if any(len(image) > 16_000_000 for image in payload.images):
            raise HTTPException(422, "structure_image_too_large")
        try:
            return await submit(runtime.infer, payload.images)
        except ValueError as error:
            raise HTTPException(503, str(error)) from None

    return app


if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser()
    parser.add_argument("command", choices=("download", "serve"))
    parser.add_argument("--models-root", type=Path, required=True)
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=5177)
    parser.add_argument("--idle-seconds", type=int, default=60)
    args = parser.parse_args()
    if args.command == "download":
        install_model(args.models_root)
    else:
        import uvicorn
        gpu_uuid = bind_physical_gpu()
        uvicorn.run(create_app(StructureProcess(args.models_root, args.idle_seconds),
                    os.environ.get("LIBRARY_STRUCTURE_TOKEN") or os.environ.get("LIBRARY_SEMANTIC_TOKEN", ""),
                    gpu_uuid=gpu_uuid),
                    host=args.host, port=args.port, access_log=False)
