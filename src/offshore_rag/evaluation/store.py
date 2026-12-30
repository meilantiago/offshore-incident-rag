"""EvaluationStore: what the evaluation reads of the corpus, besides `CorpusStore` and `RetrievalStore`. Never writes."""

from __future__ import annotations

import hashlib
from collections.abc import Collection, Mapping
from contextlib import AbstractContextManager
from dataclasses import dataclass
from typing import Any

import psycopg

from offshore_rag.ingestion.pdf import PageText
from offshore_rag.ingestion.store import CorpusStore
from offshore_rag.retrieval.store import EmbeddingConfig, RetrievalStore


@dataclass(frozen=True)
class GoldenDocument:
    """A stored document whose file is quoted by a golden passage, from this or from another URL."""

    id: int
    source_url: str
    doc_type: str
    sha256: str
    pages: tuple[PageText, ...]


@dataclass(frozen=True)
class GoldenChunk:
    """A chunk of a `GoldenDocument`, with what is needed to locate it in its pages."""

    id: int
    document_id: int
    source_url: str
    chunker: str
    chunker_params: Mapping[str, Any]
    ordinal: int
    page_start: int
    page_end: int
    text: str


def corpus_fingerprint(hashes: Mapping[str, str]) -> str:
    """Identifies the stored documents, from the content hash of each one by source URL."""
    lines = sorted(f"{url}, {sha256}\n" for url, sha256 in hashes.items())
    return hashlib.sha256("".join(lines).encode("utf-8")).hexdigest()


class EvaluationStore:
    def __init__(self, conn: psycopg.Connection[Any]) -> None:
        self._conn = conn
        self._corpus = CorpusStore(conn)
        self._retrieval = RetrievalStore(conn)

    def snapshot(self) -> AbstractContextManager[None]:
        """Every read of this connection inside sees the corpus as it was at the first one."""
        return self._retrieval.snapshot()

    def document_hashes(self) -> dict[str, str]:
        """The content hash of every stored document, by source URL."""
        return self._corpus.document_hashes()

    def documents_with_hash(self, hashes: Collection[str]) -> list[GoldenDocument]:
        """Every stored document with one of these content hashes, whatever its URL, with its pages; in id order."""
        rows = self._conn.execute(
            "SELECT id, source_url, doc_type, sha256 FROM documents WHERE sha256 = ANY(%s) ORDER BY id",
            (list(hashes),),
        ).fetchall()
        return [GoldenDocument(int(r[0]), r[1], r[2], r[3], tuple(self._corpus.load_pages(int(r[0])))) for r in rows]

    def chunks(self, document_ids: Collection[int]) -> list[GoldenChunk]:
        """The chunks of these documents in every strategy, by document, strategy and ordinal."""
        rows = self._conn.execute(
            "SELECT c.id, c.document_id, d.source_url, c.chunker, c.chunker_params, c.ordinal, c.page_start, "
            "c.page_end, c.text FROM chunks c JOIN documents d ON d.id = c.document_id WHERE c.document_id = ANY(%s) "
            "ORDER BY c.document_id, c.chunker, c.ordinal",
            (list(document_ids),),
        ).fetchall()
        return [GoldenChunk(*r) for r in rows]

    def truncated_chunk_ids(self, chunk_ids: Collection[int], config: EmbeddingConfig) -> set[int]:
        """Which of these chunks were over the input limit of the model of this configuration."""
        rows = self._conn.execute(
            "SELECT e.chunk_id FROM chunk_embeddings e JOIN embedding_configs g ON g.id = e.config_id "
            "WHERE e.chunk_id = ANY(%s) AND e.truncated AND (g.model, g.revision, g.text_form) = (%s, %s, %s)",
            (list(chunk_ids), config.model, config.revision, config.text_form),
        ).fetchall()
        return {int(r[0]) for r in rows}

    def strategy_params(self, strategies: Collection[str]) -> dict[str, list[Mapping[str, Any]]]:
        """The different parameters of the stored chunks of each strategy: more than one after a partial `rechunk`."""
        rows = self._conn.execute(
            "SELECT DISTINCT chunker, chunker_params FROM chunks WHERE chunker = ANY(%s) "
            "ORDER BY chunker, chunker_params",
            (list(strategies),),
        ).fetchall()
        return {strategy: [r[1] for r in rows if r[0] == strategy] for strategy in strategies}
