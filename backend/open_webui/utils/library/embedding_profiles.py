"""Versioned retrieval models and their embedding input contracts."""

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
