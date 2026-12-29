"""RetrievalStore: the embeddings of the chunks and what each strategy still lacks (plan.md#Migration 0003).

The searchable text is always read through the SQL function `chunk_search_text`, its only definition. The connection
is in autocommit mode; each batch of embeddings is written in its own transaction.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

import psycopg


@dataclass(frozen=True)
class EmbeddingConfig:
    """Two embeddings are comparable only when model, revision and text form are equal."""

    model: str
    revision: str
    text_form: str
    dimension: int


@dataclass(frozen=True)
class PendingChunk:
    id: int
    search_text: str


@dataclass(frozen=True)
class NewEmbedding:
    chunk_id: int
    vector: Sequence[float]
    truncated: bool


@dataclass(frozen=True)
class ChunkRef:
    source_url: str
    ordinal: int


@dataclass(frozen=True)
class Coverage:
    """How much of a strategy the semantic search can see with one configuration (AC-003-10)."""

    documents: int  # in the whole corpus
    chunks: int  # of the strategy
    missing_chunks: int  # of the strategy, without an embedding of the configuration
    missing_documents: int  # with at least one missing chunk
    other_configs: tuple[EmbeddingConfig, ...]  # that have embeddings of the strategy's chunks


class RetrievalStore:
    def __init__(self, conn: psycopg.Connection[Any]) -> None:
        self._conn = conn

    def stored_strategies(self) -> list[str]:
        rows = self._conn.execute("SELECT DISTINCT chunker FROM chunks ORDER BY chunker").fetchall()
        return [r[0] for r in rows]

    def get_or_create_config(self, config: EmbeddingConfig) -> int:
        self._conn.execute(
            "INSERT INTO embedding_configs (model, revision, text_form, dimension) VALUES (%s, %s, %s, %s) "
            "ON CONFLICT (model, revision, text_form) DO NOTHING",
            (config.model, config.revision, config.text_form, config.dimension),
        )
        row = self._conn.execute(
            "SELECT id FROM embedding_configs WHERE (model, revision, text_form) = (%s, %s, %s)",
            (config.model, config.revision, config.text_form),
        ).fetchone()
        assert row is not None  # inserted above, and configurations are never deleted
        return int(row[0])

    def missing_chunks(self, strategy: str, config_id: int) -> list[PendingChunk]:
        """The strategy's chunks without an embedding of the configuration, shortest first."""
        rows = self._conn.execute(
            "SELECT c.id, t.search_text FROM chunks c "
            "CROSS JOIN LATERAL (SELECT chunk_search_text(c.section, c.text) AS search_text) t "
            "WHERE c.chunker = %s AND NOT EXISTS "
            "(SELECT 1 FROM chunk_embeddings e WHERE e.chunk_id = c.id AND e.config_id = %s) "
            "ORDER BY length(t.search_text), c.id",
            (strategy, config_id),
        ).fetchall()
        return [PendingChunk(int(r[0]), r[1]) for r in rows]

    def save_embeddings(self, config_id: int, embeddings: Sequence[NewEmbedding]) -> int:
        """Store a batch in one transaction; returns how many were new. A stored embedding is never overwritten."""
        with self._conn.transaction(), self._conn.cursor() as cur:
            cur.executemany(
                "INSERT INTO chunk_embeddings (chunk_id, config_id, embedding, truncated) "
                "VALUES (%s, %s, %s::public.vector, %s) ON CONFLICT (chunk_id, config_id) DO NOTHING",
                [(e.chunk_id, config_id, _vector_literal(e.vector), e.truncated) for e in embeddings],
            )
            return cur.rowcount

    def coverage(self, strategy: str, config: EmbeddingConfig) -> Coverage:
        key = (config.model, config.revision, config.text_form)
        row = self._conn.execute(
            "SELECT (SELECT count(*) FROM documents), count(*), count(*) FILTER (WHERE e.chunk_id IS NULL), "
            "count(DISTINCT c.document_id) FILTER (WHERE e.chunk_id IS NULL) "
            "FROM chunks c LEFT JOIN chunk_embeddings e ON e.chunk_id = c.id AND e.config_id = "
            "(SELECT id FROM embedding_configs WHERE (model, revision, text_form) = (%s, %s, %s)) "
            "WHERE c.chunker = %s",
            (*key, strategy),
        ).fetchone()
        assert row is not None  # an aggregate without GROUP BY always yields one row
        others = self._conn.execute(
            "SELECT g.model, g.revision, g.text_form, g.dimension FROM embedding_configs g "
            "WHERE (g.model, g.revision, g.text_form) <> (%s, %s, %s) AND EXISTS "
            "(SELECT 1 FROM chunk_embeddings e JOIN chunks c ON c.id = e.chunk_id "
            "WHERE e.config_id = g.id AND c.chunker = %s) ORDER BY g.id",
            (*key, strategy),
        ).fetchall()
        return Coverage(
            documents=int(row[0]),
            chunks=int(row[1]),
            missing_chunks=int(row[2]),
            missing_documents=int(row[3]),
            other_configs=tuple(EmbeddingConfig(r[0], r[1], r[2], int(r[3])) for r in others),
        )

    def truncated_chunks(self, strategy: str, config_id: int) -> list[ChunkRef]:
        """The strategy's chunks that were over the input limit of the model."""
        rows = self._conn.execute(
            "SELECT d.source_url, c.ordinal FROM chunk_embeddings e JOIN chunks c ON c.id = e.chunk_id "
            "JOIN documents d ON d.id = c.document_id WHERE e.config_id = %s AND e.truncated AND c.chunker = %s "
            "ORDER BY d.source_url, c.ordinal",
            (config_id, strategy),
        ).fetchall()
        return [ChunkRef(r[0], int(r[1])) for r in rows]

    def documents_without_chunks(self, strategy: str) -> list[str]:
        """Source URLs of the documents that a search of the strategy can never find."""
        rows = self._conn.execute(
            "SELECT d.source_url FROM documents d WHERE NOT EXISTS "
            "(SELECT 1 FROM chunks c WHERE c.document_id = d.id AND c.chunker = %s) ORDER BY d.source_url",
            (strategy,),
        ).fetchall()
        return [r[0] for r in rows]


def _vector_literal(vector: Sequence[float]) -> str:
    return "[" + ",".join(str(float(x)) for x in vector) + "]"
