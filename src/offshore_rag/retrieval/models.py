"""The pinned models, their interfaces and their errors (ADR-0004).

The names and commits are constants, not settings: changing one changes the embedding configuration and goes through
an ADR. Importing this module loads no model library.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Literal, Protocol

Stage = Literal["embedding", "reranking"]


@dataclass(frozen=True)
class EmbeddingModelSpec:
    model: str
    revision: str  # full commit hash
    dimension: int
    query_instruction: str  # put before queries, never before passages


@dataclass(frozen=True)
class RerankModelSpec:
    model: str
    revision: str  # full commit hash


EMBEDDING_MODEL = EmbeddingModelSpec(
    model="BAAI/bge-small-en-v1.5",
    revision="5c38ec7c405ec4b44b94cc5a9bb96e735b38267a",
    dimension=384,
    query_instruction="Represent this sentence for searching relevant passages: ",
)
RERANK_MODEL = RerankModelSpec(
    model="cross-encoder/ms-marco-MiniLM-L6-v2",
    revision="233902d25c440f23af6f7d6e94d2946bac0bee0a",
)

# Which text of a chunk is embedded: the SQL function `chunk_search_text`. A change to that function changes this.
TEXT_FORM = "label+text/1"


@dataclass(frozen=True)
class Embedded:
    vector: Sequence[float]  # normalized
    truncated: bool  # the input was over the model's limit


class Embedder(Protocol):
    def embed_passages(self, texts: Sequence[str]) -> list[Embedded]: ...

    def embed_query(self, text: str) -> Embedded:
        """Adds the model's query instruction."""
        ...


@dataclass(frozen=True)
class RerankScore:
    score: float
    truncated: bool


class Reranker(Protocol):
    def score(self, query: str, passages: Sequence[str]) -> list[RerankScore]: ...


class ModelError(RuntimeError):
    """A model that cannot be loaded or fails while running (AC-003-11)."""

    def __init__(self, *, model: str, stage: Stage, reason: str) -> None:
        super().__init__(f"the {stage} model {model} failed: {reason}")
        self.model = model
        self.stage: Stage = stage
        self.reason = reason


def load_embedder(spec: EmbeddingModelSpec) -> Embedder:
    from offshore_rag.retrieval.local_models import LocalEmbedder  # it imports this module

    return LocalEmbedder(spec)


def load_reranker(spec: RerankModelSpec) -> Reranker:
    from offshore_rag.retrieval.local_models import LocalReranker

    return LocalReranker(spec)
