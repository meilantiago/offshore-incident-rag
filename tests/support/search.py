"""Doubles for the unit tests of `run_search` (spec 003): a store and models that need no database."""

from __future__ import annotations

from collections.abc import Callable, Iterator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass, field, replace
from typing import Any

from offshore_rag.retrieval import models
from offshore_rag.retrieval.models import Embedded, EmbeddingModelSpec, ModelError, RerankModelSpec, RerankScore
from offshore_rag.retrieval.search import SearchRequest, SearchResponse, run_search
from offshore_rag.retrieval.store import Coverage, EmbeddingConfig, RetrievalStore, StoredChunk
from tests.support.structure import FIXED

COMPLETE = Coverage(documents=3, chunks=100, missing_chunks=0, missing_documents=0, other_configs=())


class FakeStore(RetrievalStore):
    """Rankings and coverage given by the test. `events` is what happened, in order, with the models included."""

    def __init__(
        self, lexical: Sequence[int] = (), semantic: Sequence[int] = (1,), coverage: Coverage = COMPLETE
    ) -> None:
        self.lexical, self.semantic, self.state = list(lexical), list(semantic), coverage
        self.events: list[str] = []
        self.limits: list[int] = []
        self.on_read: Callable[[str], None] = lambda name: None

    def _read(self, name: str) -> None:
        self.events.append(name)
        self.on_read(name)

    @contextmanager
    def snapshot(self) -> Iterator[None]:
        self.events.append("begin")
        yield
        self.events.append("end")

    def coverage(self, strategy: str, config: EmbeddingConfig) -> Coverage:
        self._read("coverage")
        return self.state

    def lexical_ranking(self, query: str, strategy: str, limit: int) -> list[int]:
        self._read("lexical")
        self.limits.append(limit)
        return self.lexical[:limit]

    def semantic_ranking(
        self, vector: Sequence[float], strategy: str, config: EmbeddingConfig, limit: int
    ) -> list[int]:
        self._read("semantic")
        self.limits.append(limit)
        return self.semantic[:limit]

    def chunks(self, chunk_ids: Sequence[int]) -> list[StoredChunk]:
        self._read("chunks")
        return [
            StoredChunk(i, f"https://x.test/{i}.pdf", "panel_report", 1, 2, FIXED, "LABEL", f"t{i}", f"LABEL t{i}")
            for i in chunk_ids
        ]


@dataclass
class FakeModels:
    """Both models. `scores` maps a passage to its score; the others get 0."""

    events: list[str]
    scores: dict[str, float] = field(default_factory=dict)
    truncated: set[str] = field(default_factory=set)  # the passages, or the query, over the input limit
    fails: str | None = None  # the event at which a model fails
    on_call: Callable[[str], None] = lambda name: None
    passages: list[str] = field(default_factory=list)

    def _event(self, name: str, stage: Any) -> None:
        self.events.append(name)
        self.on_call(name)
        if self.fails == name:
            raise ModelError(model="org/m", stage=stage, reason="told to fail")

    def load_embedder(self, spec: EmbeddingModelSpec) -> FakeModels:
        assert spec == models.EMBEDDING_MODEL
        self._event("load embedder", "embedding")
        return self

    def load_reranker(self, spec: RerankModelSpec) -> FakeModels:
        assert spec == models.RERANK_MODEL
        self._event("load reranker", "reranking")
        return self

    def embed_passages(self, texts: Sequence[str]) -> list[Embedded]:
        raise AssertionError("a search embeds no passage")

    def embed_query(self, text: str) -> Embedded:
        self._event("embed query", "embedding")
        return Embedded(vector=[1.0], truncated=text in self.truncated)

    def score(self, query: str, passages: Sequence[str]) -> list[RerankScore]:
        self._event("rerank", "reranking")
        self.passages = list(passages)
        return [RerankScore(self.scores.get(p, 0.0), truncated=p in self.truncated) for p in passages]


def request(**changes: Any) -> SearchRequest:
    return replace(SearchRequest(query="crane", strategy=FIXED, limit=10, rerank=True, candidates=50), **changes)


def run(store: FakeStore, search: SearchRequest, scores: dict[str, float] | None = None) -> SearchResponse:
    doubles = FakeModels(store.events, scores or {})
    return run_search(store, search, doubles.load_embedder, doubles.load_reranker)
