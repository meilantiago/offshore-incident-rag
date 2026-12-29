"""`run_embed`: one embedding per chunk for the current configuration, only where one is missing (plan.md#Embedding build).

Each batch is stored in its own transaction, so a run that stops halfway loses at most one batch and the next run
continues from there. The summary is read from the database, so what an earlier run found stays listed.
"""

from __future__ import annotations

import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass

from offshore_rag.ingestion.structural_report import NoChunksError
from offshore_rag.retrieval import models
from offshore_rag.retrieval.models import Embedder, EmbeddingModelSpec, ModelError
from offshore_rag.retrieval.store import ChunkRef, NewEmbedding, PendingChunk, RetrievalStore, current_config

BATCH_SIZE = 32


class EmbedError(RuntimeError):
    """The embedding model failed. What was stored before stays valid (AC-003-11)."""

    def __init__(self, cause: ModelError, chunks_left: int) -> None:
        super().__init__(
            f"{cause}. {chunks_left} chunk(s) are left without an embedding; those already stored remain valid, "
            "and the next `offshore-rag embed` continues from them"
        )
        self.chunks_left = chunks_left


@dataclass(frozen=True)
class StrategySummary:
    strategy: str
    embedded: int
    already_embedded: int
    truncated: list[ChunkRef]
    documents_without_chunks: list[str]
    seconds: float


@dataclass(frozen=True)
class EmbedSummary:
    model: str
    revision: str
    text_form: str
    strategies: list[StrategySummary]
    total_seconds: float

    def format(self) -> str:
        lines = [
            "Embedding summary",
            f"Model: {self.model} (revision {self.revision}, text form {self.text_form})",
        ]
        for s in self.strategies:
            lines.append(s.strategy)
            lines.append(f"  chunks embedded: {s.embedded}")
            lines.append(f"  chunks that already had an embedding: {s.already_embedded}")
            lines.append(f"  chunks over the input limit, embedded from the part that fits: {len(s.truncated)}")
            lines += [f"    ordinal {c.ordinal} of {c.source_url}" for c in s.truncated]
            lines.append(f"  documents without chunks, which search cannot find: {len(s.documents_without_chunks)}")
            lines += [f"    {url}" for url in s.documents_without_chunks]
            lines.append(f"  duration: {s.seconds:.1f} s")
        lines.append(f"Total duration, with the model loading: {self.total_seconds:.1f} s")
        return "\n".join(lines)


def run_embed(
    store: RetrievalStore,
    strategies: Sequence[str] | None,
    load_embedder: Callable[[EmbeddingModelSpec], Embedder],
    clock: Callable[[], float] = time.perf_counter,
) -> EmbedSummary:
    """Build the missing embeddings of the given strategies, or of every stored one when `None`.

    Raises `NoChunksError` before loading the model if a strategy has no chunks, and `EmbedError` if the model fails.
    """
    start = clock()
    stored = store.stored_strategies()
    requested = list(dict.fromkeys(strategies)) if strategies is not None else stored
    absent = [s for s in requested if s not in stored]
    config = current_config()
    if not requested:
        raise NoChunksError([])
    if absent:
        raise NoChunksError(absent, empty_corpus=store.coverage(absent[0], config).documents == 0)

    spec = models.EMBEDDING_MODEL
    config_id = store.get_or_create_config(config)
    pending = {s: store.missing_chunks(s, config_id) for s in requested}
    done: list[StrategySummary] = []
    try:
        embedder = load_embedder(spec) if any(pending.values()) else None
        for strategy in requested:
            strategy_start = clock()
            coverage = store.coverage(strategy, config)
            embedded = 0 if embedder is None else _embed_chunks(store, config_id, embedder, pending[strategy])
            done.append(
                StrategySummary(
                    strategy=strategy,
                    embedded=embedded,
                    already_embedded=coverage.chunks - coverage.missing_chunks,
                    truncated=store.truncated_chunks(strategy, config_id),
                    documents_without_chunks=store.documents_without_chunks(strategy),
                    seconds=clock() - strategy_start,
                )
            )
    except ModelError as e:
        raise EmbedError(e, sum(store.coverage(s, config).missing_chunks for s in requested)) from e
    return EmbedSummary(spec.model, spec.revision, models.TEXT_FORM, done, clock() - start)


def _embed_chunks(store: RetrievalStore, config_id: int, embedder: Embedder, chunks: Sequence[PendingChunk]) -> int:
    """Embed and store the chunks batch by batch; returns how many embeddings were stored."""
    stored = 0
    for i in range(0, len(chunks), BATCH_SIZE):
        batch = chunks[i : i + BATCH_SIZE]
        vectors = embedder.embed_passages([c.search_text for c in batch])
        stored += store.save_embeddings(
            config_id, [NewEmbedding(c.id, v.vector, v.truncated) for c, v in zip(batch, vectors, strict=True)]
        )
    return stored
