"""Versioned retrieval models and their embedding input contracts."""

import math
from typing import NamedTuple

import numpy as np


class EmbeddingProfile(NamedTuple):
    model_id: str
    revision: str
    dimension: int
    query_instruction: str = ""


BGE = EmbeddingProfile("BAAI/bge-m3", "5617a9f61b028005a4858fdac845db406aefb181", 1024)
QWEN = EmbeddingProfile("Qwen/Qwen3-Embedding-4B", "5cf2132abc99cad020ac570b19d031efec650f2b", 2560,
                        "Given a scientific search query, retrieve research passages that answer the query")
EMBEDDING_PROFILES = {"bge-m3": BGE, "qwen3-4b": QWEN}


_NUMBERS = frozenset((int, float))
VECTOR_DTYPE = "<f4"


def validate_vector(vector, dimension: int) -> float:
    """Return a usable JSON vector's L2 norm."""
    # set(map(type, ...)) keeps the exact int/float rule (no bool or str) without a Python-level loop.
    if not isinstance(vector, list) or len(vector) != dimension or not _NUMBERS.issuperset(map(type, vector)):
        raise ValueError("invalid_embedding_vector")
    try:
        norm = math.hypot(*vector)
    except OverflowError as error:
        raise ValueError("invalid_embedding_vector") from error
    if not math.isfinite(norm):
        raise ValueError("invalid_embedding_vector")
    if norm < 1e-9:
        raise ValueError("empty_embedding_vector")
    return norm


def is_valid_vector(vector, dimension: int) -> bool:
    try:
        validate_vector(vector, dimension)
    except ValueError:
        return False
    return True


def encode_vector(vector) -> bytes | None:
    """Store the exact float32 row that recall builds from a usable JSON vector, or nothing."""
    if not isinstance(vector, list):
        return None
    try:
        norm = validate_vector(vector, len(vector))
    except ValueError:
        return None
    return (np.asarray(vector, dtype=np.float64) / norm).astype(VECTOR_DTYPE).tobytes()


def binary_rows(blobs, dimension: int):
    """Decode stored float32 rows; return the usable row mask and the matrix of those rows."""
    size = dimension * np.dtype(VECTOR_DTYPE).itemsize
    usable = np.fromiter((isinstance(blob, (bytes, memoryview)) and len(blob) == size for blob in blobs),
                         dtype=bool, count=len(blobs))
    matrix = np.frombuffer(b"".join(bytes(blob) for blob, ok in zip(blobs, usable) if ok),
                           dtype=VECTOR_DTYPE).reshape(-1, dimension)
    with np.errstate(over="ignore", invalid="ignore"):
        norms = np.linalg.norm(matrix.astype(np.float64), axis=1)
    keep = np.isfinite(norms) & (norms >= 1e-9)
    usable[usable] = keep
    return usable, matrix[keep]
