"""`run_search`: lexical and semantic rankings, their fusion and the reranking of the best candidates (plan.md#Search).

The results are passages to read, never an answer. A model that fails ends the search: there is no partial fallback.
"""

from __future__ import annotations

import time
from collections.abc import Callable, Iterator, Sequence
from contextlib import AbstractContextManager, contextmanager
from dataclasses import asdict, dataclass

import structlog

from offshore_rag.ingestion.chunking import available_strategies
from offshore_rag.retrieval import models
from offshore_rag.retrieval.models import Embedder, EmbeddingModelSpec, Reranker, RerankModelSpec, RerankScore
from offshore_rag.retrieval.store import Coverage, EmbeddingConfig, RetrievalStore, StoredChunk, current_config

RRF_CONSTANT = 60  # ADR-0005

Timed = Callable[[str], AbstractContextManager[None]]  # measures the stage with this name

log = structlog.get_logger()


class InvalidSearchError(ValueError):
    """The query, the limit or the strategy cannot be used (AC-003-09)."""


class CoverageError(RuntimeError):
    """The strategy cannot be searched at all; the message says why and which command fixes it (AC-003-10)."""


@dataclass(frozen=True)
class SearchRequest:
    """Validated when it is built, so an invalid search reaches neither the database nor a model."""

    query: str
    strategy: str
    limit: int
    rerank: bool
    candidates: int

    def __post_init__(self) -> None:
        if not self.query.strip():
            raise InvalidSearchError("the query is empty")
        if self.limit < 1:
            raise InvalidSearchError(f"the limit must be at least 1, not {self.limit}")
        available = available_strategies()
        if self.strategy not in available:
            raise InvalidSearchError(f"unknown strategy {self.strategy} (available strategies: {', '.join(available)})")

    @property
    def candidate_count(self) -> int:
        """How many chunks each search contributes and how many fused ones are reranked."""
        return max(self.candidates, self.limit)


@dataclass(frozen=True)
class FusedChunk:
    chunk_id: int
    found_by: tuple[str, ...]  # "lexical", "semantic" or both


@dataclass(frozen=True)
class Candidates:
    """What both searches found for a query, and the best of their fusion."""

    query: str
    query_truncated: bool  # it was over the input limit of the embedding model
    lexical: list[int]  # chunk ids, best first
    semantic: list[int]
    fused: list[FusedChunk]
    chunks: list[StoredChunk]  # those of `fused`, in the same order


@dataclass(frozen=True)
class Ranking:
    chunks: list[StoredChunk]  # the final order, not cut to the limit of the request
    scores: list[RerankScore] | None  # in the order of the candidates; None when reranking is off


@dataclass(frozen=True)
class Notice:
    code: str
    message: str


@dataclass(frozen=True)
class SearchResult:
    rank: int
    source_url: str
    doc_type: str
    page_start: int
    page_end: int
    chunk_id: int
    strategy: str
    section: str | None
    text: str  # exactly as stored
    found_by: tuple[str, ...]


@dataclass(frozen=True)
class Durations:
    """Milliseconds. `total` also covers the reads that belong to no stage."""

    model_load: float
    query_embedding: float
    lexical: float
    semantic: float
    fusion: float
    reranking: float | None  # None when it is off
    total: float


@dataclass(frozen=True)
class SearchResponse:
    query: str
    strategy: str
    reranked: bool
    notices: list[Notice]
    results: list[SearchResult]
    durations_ms: Durations
    partial: bool  # semantic search could not see every chunk of the strategy


def fuse(lexical: Sequence[int], semantic: Sequence[int]) -> list[FusedChunk]:
    """Reciprocal rank fusion of two rankings of chunk ids, best first; ties by chunk id."""
    scores: dict[int, float] = {}
    found_by: dict[int, tuple[str, ...]] = {}
    for name, ranking in (("lexical", lexical), ("semantic", semantic)):
        for rank, chunk_id in enumerate(ranking, start=1):
            scores[chunk_id] = scores.get(chunk_id, 0.0) + 1 / (RRF_CONSTANT + rank)
            found_by[chunk_id] = (*found_by.get(chunk_id, ()), name)
    return [FusedChunk(i, found_by[i]) for i in sorted(scores, key=lambda i: (-scores[i], i))]


def find_candidates(store: RetrievalStore, request: SearchRequest, embedder: Embedder, timed: Timed) -> Candidates:
    """Both rankings, their fusion and its chunks. The caller opens the snapshot and has checked the coverage."""
    count = request.candidate_count
    with timed("query_embedding"):
        embedded = embedder.embed_query(request.query)
    with timed("lexical"):
        lexical = store.lexical_ranking(request.query, request.strategy, count)
    with timed("semantic"):
        semantic = store.semantic_ranking(embedded.vector, request.strategy, current_config(), count)
    with timed("fusion"):
        fused = fuse(lexical, semantic)[:count]
    chunks = store.chunks([f.chunk_id for f in fused])
    return Candidates(request.query, embedded.truncated, lexical, semantic, fused, chunks)


def order_candidates(candidates: Candidates, reranker: Reranker | None, timed: Timed) -> Ranking:
    """The candidates by the score of the reranking model, or in the fusion order without one. Reads no database."""
    if reranker is None:
        return Ranking(candidates.chunks, None)
    with timed("reranking"):
        scores = reranker.score(candidates.query, [c.search_text for c in candidates.chunks])
        return Ranking(_by_score(candidates.chunks, scores), scores)


def run_search(
    store: RetrievalStore,
    request: SearchRequest,
    load_embedder: Callable[[EmbeddingModelSpec], Embedder],
    load_reranker: Callable[[RerankModelSpec], Reranker],
    clock: Callable[[], float] = time.perf_counter,
) -> SearchResponse:
    """The best chunks of the strategy for the query.

    Raises `CoverageError` before loading any model if the strategy cannot be searched, and `ModelError` if a model
    cannot be loaded or fails.
    """
    start = clock()
    elapsed: dict[str, float] = {}

    @contextmanager
    def timed(stage: str) -> Iterator[None]:
        stage_start = clock()
        yield
        elapsed[stage] = (clock() - stage_start) * 1000.0

    config = current_config()
    with store.snapshot():
        coverage = store.coverage(request.strategy, config)
        check_coverage(coverage, request.strategy, config)
        with timed("model_load"):
            embedder = load_embedder(models.EMBEDDING_MODEL)
            reranker = load_reranker(models.RERANK_MODEL) if request.rerank else None
        candidates = find_candidates(store, request, embedder, timed)
    ranking = order_candidates(candidates, reranker, timed)

    found_by = {f.chunk_id: f.found_by for f in candidates.fused}
    response = SearchResponse(
        query=request.query,
        strategy=request.strategy,
        reranked=reranker is not None,
        notices=_notices(
            lexical_match=bool(candidates.lexical),
            query_truncated=candidates.query_truncated,
            scores=ranking.scores,
            coverage=coverage,
        ),
        results=[_result(rank, c, found_by[c.id]) for rank, c in enumerate(ranking.chunks[: request.limit], start=1)],
        durations_ms=Durations(
            model_load=elapsed["model_load"],
            query_embedding=elapsed["query_embedding"],
            lexical=elapsed["lexical"],
            semantic=elapsed["semantic"],
            fusion=elapsed["fusion"],
            reranking=elapsed.get("reranking"),
            total=(clock() - start) * 1000.0,
        ),
        partial=coverage.missing_chunks > 0,
    )
    # Counts and durations only: the query is never logged.
    log.info(
        "search.completed",
        strategy=response.strategy,
        reranked=response.reranked,
        lexical_candidates=len(candidates.lexical),
        semantic_candidates=len(candidates.semantic),
        results=len(response.results),
        chunks_without_embedding=coverage.missing_chunks,
        durations_ms={k: None if v is None else round(v, 1) for k, v in asdict(response.durations_ms).items()},
    )
    return response


def check_coverage(coverage: Coverage, strategy: str, config: EmbeddingConfig) -> None:
    """Raises `CoverageError` if the strategy cannot be searched at all."""
    if coverage.documents == 0:
        raise CoverageError("the corpus is empty; run `offshore-rag ingest` first")
    if coverage.chunks == 0:
        raise CoverageError(f"no chunks stored for strategy {strategy}; run `offshore-rag rechunk` with it first")
    if coverage.missing_chunks < coverage.chunks:
        return
    if coverage.other_configs:
        stored = ", ".join(c.describe() for c in coverage.other_configs)
        raise CoverageError(
            f"the embeddings of strategy {strategy} were built with another configuration. Stored: {stored}. "
            f"Current: {config.describe()}. Run `offshore-rag embed` first"
        )
    raise CoverageError(f"no embeddings stored for strategy {strategy}; run `offshore-rag embed` first")


def _by_score(chunks: Sequence[StoredChunk], scores: Sequence[RerankScore]) -> list[StoredChunk]:
    """Highest score first; the sort is stable, so ties keep the fusion order."""
    pairs = sorted(zip(chunks, scores, strict=True), key=lambda pair: -pair[1].score)
    return [chunk for chunk, _ in pairs]


def _result(rank: int, chunk: StoredChunk, found_by: tuple[str, ...]) -> SearchResult:
    return SearchResult(
        rank=rank,
        source_url=chunk.source_url,
        doc_type=chunk.doc_type,
        page_start=chunk.page_start,
        page_end=chunk.page_end,
        chunk_id=chunk.id,
        strategy=chunk.strategy,
        section=chunk.section,
        text=chunk.text,
        found_by=found_by,
    )


def _notices(
    *, lexical_match: bool, query_truncated: bool, scores: Sequence[RerankScore] | None, coverage: Coverage
) -> list[Notice]:
    """What the reader must know about these results (plan.md#Notices). `scores` is None when reranking is off."""
    notices = [
        Notice(
            "passages_not_answer",
            "These results are passages to read, not an answer: a passage in this list does not mean that the corpus "
            "answers the query.",
        )
    ]
    if not lexical_match:
        notices.append(
            Notice(
                "no_lexical_match",
                "No chunk of this strategy contains any of the words of the query (very common words are not "
                "searched). The results are only the nearest passages by meaning.",
            )
        )
    if query_truncated:
        notices.append(
            Notice(
                "query_truncated",
                "The query is over the input limit of the embedding model: semantic search used only its beginning.",
            )
        )
    if scores is None:
        notices.append(
            Notice("rerank_off", "Reranking is off: the results are in the order of the fusion of both searches.")
        )
    elif cut := sum(s.truncated for s in scores):
        notices.append(
            Notice(
                "rerank_truncated",
                f"The reranking model did not read {cut} of the {len(scores)} candidate passages to the end: with the "
                "query they are over its input limit.",
            )
        )
    if coverage.missing_chunks:
        notices.append(
            Notice(
                "partial_embeddings",
                f"Semantic search could not see {coverage.missing_chunks} chunk(s) of {coverage.missing_documents} "
                "document(s), which have no current embedding. Run `offshore-rag embed` to add them.",
            )
        )
    return notices
