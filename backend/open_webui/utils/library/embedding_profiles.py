"""Versioned retrieval models and their embedding input contracts."""

import math
from typing import NamedTuple


class EmbeddingProfile(NamedTuple):
    model_id: str
    revision: str
    dimension: int
    query_instruction: str = ""


BGE = EmbeddingProfile("BAAI/bge-m3", "5617a9f61b028005a4858fdac845db406aefb181", 1024)
QWEN = EmbeddingProfile("Qwen/Qwen3-Embedding-4B", "5cf2132abc99cad020ac570b19d031efec650f2b", 2560,
                        "Given a scientific search query, retrieve research passages that answer the query")
EMBEDDING_PROFILES = {"bge-m3": BGE, "qwen3-4b": QWEN}


def validate_vector(vector, dimension: int) -> float:
    """Return a usable JSON vector's L2 norm."""
    if (not isinstance(vector, list) or len(vector) != dimension
            or not all(type(value) in (int, float) for value in vector)):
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
