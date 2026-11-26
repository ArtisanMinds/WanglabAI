"""Expose only the Library services' physical GPU to CUDA workers."""

import os
import subprocess


PHYSICAL_GPU_INDEX = 0


def bind_physical_gpu():
    uuid = subprocess.check_output([
        "nvidia-smi", f"--id={PHYSICAL_GPU_INDEX}", "--query-gpu=uuid", "--format=csv,noheader",
    ], text=True).strip()
    if not uuid.startswith("GPU-") or len(uuid.splitlines()) != 1:
        raise ValueError("library_gpu_uuid_unavailable")
    os.environ["CUDA_VISIBLE_DEVICES"] = uuid
    return uuid
