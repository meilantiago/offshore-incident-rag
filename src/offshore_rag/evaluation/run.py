"""The commands of the evaluation (plan.md#Evaluation run): `run_check` compares the golden items with the stored
corpus, and `run_retrieval_evaluation` measures the results of `search` on them.

Any problem that prevents a full measurement ends the run with an error: there are no partial figures.
"""

from __future__ import annotations

import statistics
import time
from collections import Counter
from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from fractions import Fraction
from pathlib import Path
from typing import Any

import psycopg
import structlog

from offshore_rag.evaluation.golden import GoldenItem, GoldenSet, GoldenSetError, load_items
from offshore_rag.evaluation.matching import (
    SEVERAL_TYPES,
    Matches,
    Mismatch,
    chunk_positions,
    match_items,
    quoted_hashes,
)
from offshore_rag.evaluation.metrics import FIRST_RESULTS, ChunkSet, QuestionScores, Rankings, score_question
from offshore_rag.evaluation.stats import Estimate, bootstrap_intervals, sign_flip_p_value
from offshore_rag.evaluation.store import EvaluationStore, GoldenDocument, corpus_fingerprint
from offshore_rag.evaluation.thresholds import Thresholds, ThresholdsError, load_thresholds
from offshore_rag.ingestion.manifest import DOC_TYPES, ManifestEntry, ManifestError, load_manifest, pin_hashes
from offshore_rag.ingestion.word_stream import ChunkLocationError
from offshore_rag.retrieval import models
from offshore_rag.retrieval.models import Embedder, EmbeddingModelSpec, ModelError, Reranker, RerankModelSpec
from offshore_rag.retrieval.search import SearchRequest, Timed, check_coverage, find_candidates, order_candidates
from offshore_rag.retrieval.store import EmbeddingConfig, RetrievalStore, current_config

FIXED_WORDS, STRUCTURE_AWARE = STRATEGIES = ("fixed_words", "structure_aware")
PRIMARY_METRIC = "recall_at_equal_text"  # it decides the comparison (AC-004-06)
COMPARED_METRICS = (PRIMARY_METRIC, "recall_at_10")

log = structlog.get_logger()


class EvaluationError(RuntimeError):
    """The corpus or the golden set cannot be measured; the message says why and what fixes it."""


# -- eval check ---------------------------------------------------------------------------------------------------
@dataclass(frozen=True)
class CheckSummary:
    """The counts are of the items that match; the ones that do not are only in `mismatches`."""

    by_doc_type: dict[str, int]
    passages: int
    unsupported: int
    mismatches: tuple[Mismatch, ...]

    def format(self) -> str:
        lines = ["Questions that match the corpus, by document type:"]
        lines += [f"  {doc_type}: {count}" for doc_type, count in self.by_doc_type.items()]
        lines.append(f"Their passages: {self.passages}")
        lines.append(f"Questions without support in the corpus: {self.unsupported}")
        if self.mismatches:
            lines.append(f"Items that do not match the corpus: {len(self.mismatches)}")
            lines += mismatch_lines(self.mismatches)
        return "\n".join(lines)


def mismatch_lines(mismatches: Iterable[Mismatch]) -> list[str]:
    return [f"  - {m.item_id}: {m.cause}, passage {m.passage}, {m.source_url}" for m in mismatches]


def run_check(store: EvaluationStore, golden: GoldenSet) -> CheckSummary:
    """Compare every item with the stored pages. Raises `EvaluationError` if the corpus is empty."""
    with store.snapshot():
        matches = _match(store, golden).matches
    counts = Counter(m.doc_type for m in matches.items)
    shown = [*DOC_TYPES, *([SEVERAL_TYPES] if counts[SEVERAL_TYPES] else [])]
    return CheckSummary(
        by_doc_type={doc_type: counts[doc_type] for doc_type in shown},
        passages=sum(len(m.passages) for m in matches.items),
        unsupported=sum(item.unsupported for item in golden.items),
        mismatches=matches.mismatches,
    )


@dataclass(frozen=True)
class _MatchedCorpus:
    stored: dict[str, str]  # the hash of every stored document, by source URL
    documents: list[GoldenDocument]
    matches: Matches


def _match(store: EvaluationStore, golden: GoldenSet) -> _MatchedCorpus:
    stored = store.document_hashes()
    if not stored:
        raise EvaluationError("the corpus is empty; run `offshore-rag ingest` first")
    documents = store.documents_with_hash(quoted_hashes(golden.items, stored))
    return _MatchedCorpus(stored, documents, match_items(golden.items, stored, documents))


# -- eval retrieval: inputs and result ----------------------------------------------------------------------------
@dataclass(frozen=True)
class EvaluationInputs:
    golden: GoldenSet
    thresholds: Thresholds
    manifest: Sequence[ManifestEntry]


@dataclass(frozen=True)
class SearchSettings:
    """`SEARCH_RERANK` and `SEARCH_CANDIDATES`, as `search` uses them."""

    rerank: bool
    candidates: int


@dataclass(frozen=True)
class CorpusIdentity:
    documents: int
    fingerprint: str
    manifest_not_stored: list[str]  # source URLs, also of the documents stored with a hash other than the pinned one
    stored_not_in_manifest: list[str]
    strategies: dict[str, list[Mapping[str, Any]]]  # the parameters of the chunks


@dataclass(frozen=True)
class StrategyResult:
    metrics: dict[str, Estimate]
    recall_at_10_by_doc_type: dict[str, Estimate]
    recall_at_10_by_stage: dict[str, Estimate]
    short_result_share: Fraction  # of the first ten results of all the questions
    median_words_first_10: float  # over the questions, of the words of their first ten results together
    ran_out_of_results: int  # questions
    questions: tuple[QuestionScores, ...]
    durations_ms: dict[str, float]  # per search stage, over all the questions


@dataclass(frozen=True)
class Comparison:
    """`structure_aware` minus `fixed_words` in one metric."""

    estimate: Estimate
    p_value: Fraction
    significant: bool
    fixed_words_better: int  # questions
    structure_aware_better: int


@dataclass(frozen=True)
class RetrievalEvaluation:
    inputs: EvaluationInputs
    corpus: CorpusIdentity
    settings: SearchSettings
    embedding: EmbeddingConfig
    reranker: RerankModelSpec | None  # None when reranking is off
    left_out: tuple[Mismatch, ...]
    evaluated: int  # items
    unsupported: int
    strategies: dict[str, StrategyResult]
    comparison: dict[str, Comparison]  # the primary metric first
    duration_ms: float


def load_inputs(*, golden: Path, candidates: Path, thresholds: Path, manifest: Path) -> EvaluationInputs:
    """Read and validate the files of the evaluation. Raises `EvaluationError` with every problem of the first bad one.

    `candidates` are never used. They are only named when there is no golden set.
    """
    try:
        golden_set = load_items(golden, reviewed=True)
    except GoldenSetError as e:
        message = _with_problems(f"invalid golden set in {golden}; nothing was measured", e.problems)
        if not any(golden.glob("*.toml")) and any(candidates.glob("*.toml")):
            message += (
                f"\nThere are candidates in {candidates}, which are not used: a person has to review them and put the "
                f"accepted ones in {golden}."
            )
        raise EvaluationError(message) from e
    if all(item.unsupported for item in golden_set.items):
        raise EvaluationError(
            f"every question in {golden} is marked as not supported by the corpus, so retrieval has nothing to "
            "measure; add questions with passages"
        )
    try:
        limits = load_thresholds(thresholds)
    except ThresholdsError as e:
        raise EvaluationError(f"invalid thresholds; nothing was measured: {e}") from e
    try:
        entries = load_manifest(manifest)
    except ManifestError as e:
        message = _with_problems(f"invalid manifest {manifest}; nothing was measured", e.problems)
        raise EvaluationError(f"{message}\nRestore the file, or run `offshore-rag build-manifest`.") from e
    return EvaluationInputs(golden_set, limits, entries)


def _with_problems(message: str, problems: Iterable[str]) -> str:
    return "\n".join([f"{message}:", *(f"  - {p}" for p in problems)])


# -- eval retrieval: the run --------------------------------------------------------------------------------------
def run_retrieval_evaluation(
    corpus: EvaluationStore,
    retrieval: RetrievalStore,
    inputs: EvaluationInputs,
    settings: SearchSettings,
    load_embedder: Callable[[EmbeddingModelSpec], Embedder],
    load_reranker: Callable[[RerankModelSpec], Reranker],
    clock: Callable[[], float] = time.perf_counter,
) -> RetrievalEvaluation:
    """Measure both strategies on the items that match the corpus. Both stores have to use the same connection.

    Before loading any model it raises `CoverageError` if a strategy cannot be searched, and `EvaluationError` if it
    cannot be measured in full. Then `ModelError` if a model cannot be loaded, and `EvaluationError` with the item id if
    a model or the database fails on a question.
    """
    start = clock()
    config = current_config()
    golden = inputs.golden
    with corpus.snapshot():
        for strategy in STRATEGIES:
            _require_every_embedding(retrieval, strategy, config)
        matched = _match(corpus, golden)
        items, left_out = matched.matches.items, matched.matches.mismatches
        if not items:
            raise EvaluationError(
                "\n".join(["no golden item with passages matches the corpus:", *mismatch_lines(left_out)])
                + "\nIngest their documents, or correct the items."
            )
        chunk_sets = _chunk_sets(corpus, matched.documents, config)
        identity = _identity(corpus, matched.stored, inputs.manifest)
        embedder = load_embedder(models.EMBEDDING_MODEL)
        reranker = load_reranker(models.RERANK_MODEL) if settings.rerank else None
        durations: dict[str, dict[str, float]] = {strategy: {} for strategy in STRATEGIES}
        scores: dict[str, list[QuestionScores]] = {strategy: [] for strategy in STRATEGIES}
        for item in items:
            for strategy in STRATEGIES:
                timed = _adding_up(durations[strategy], clock)
                rankings, words = _search(retrieval, item.item, strategy, settings, embedder, reranker, timed)
                scores[strategy].append(score_question(item, rankings, words, chunk_sets[strategy]))

    evaluation = RetrievalEvaluation(
        inputs=inputs,
        corpus=identity,
        settings=settings,
        embedding=config,
        reranker=models.RERANK_MODEL if settings.rerank else None,
        left_out=left_out,
        evaluated=len(items),
        unsupported=sum(item.unsupported for item in golden.items),
        strategies={strategy: _strategy_result(scores[strategy], durations[strategy]) for strategy in STRATEGIES},
        comparison=_compare(scores[FIXED_WORDS], scores[STRUCTURE_AWARE], inputs.thresholds.level),
        duration_ms=(clock() - start) * 1000.0,
    )
    # Counts and durations only: a question is never logged.
    log.info(
        "evaluation.completed",
        items=len(golden.items),
        evaluated=evaluation.evaluated,
        left_out=len(left_out),
        unsupported=evaluation.unsupported,
        documents=identity.documents,
        durations_ms={
            "total": round(evaluation.duration_ms, 1),
            **{s: {stage: round(ms, 1) for stage, ms in durations[s].items()} for s in STRATEGIES},
        },
    )
    return evaluation


def _require_every_embedding(retrieval: RetrievalStore, strategy: str, config: EmbeddingConfig) -> None:
    coverage = retrieval.coverage(strategy, config)
    check_coverage(coverage, strategy, config)
    if coverage.missing_chunks:
        raise EvaluationError(
            f"{coverage.missing_chunks} of {coverage.chunks} chunks of strategy {strategy} have no current embedding, "
            "and a metric over a partial search would be wrong; run `offshore-rag embed` first"
        )


def _chunk_sets(
    corpus: EvaluationStore, documents: Sequence[GoldenDocument], config: EmbeddingConfig
) -> dict[str, ChunkSet]:
    chunks = [c for c in corpus.chunks([d.id for d in documents]) if c.chunker in STRATEGIES]
    try:
        positions = chunk_positions(documents, chunks)
    except ChunkLocationError as e:
        strategy = e.chunk.chunker
        raise EvaluationError(
            f"{e}, so passages cannot be looked for in the chunks of strategy {strategy}; run `offshore-rag rechunk` "
            "with it, and then `offshore-rag embed`"
        ) from e
    truncated = corpus.truncated_chunk_ids([c.id for c in chunks], config)
    sets = {}
    for strategy in STRATEGIES:
        held = positions.get(strategy, {})  # without the strategy when it has no chunk of these documents
        sets[strategy] = ChunkSet(held, truncated & held.keys())
    return sets


def _identity(corpus: EvaluationStore, stored: Mapping[str, str], manifest: Sequence[ManifestEntry]) -> CorpusIdentity:
    pinned = pin_hashes(manifest, stored)
    return CorpusIdentity(
        documents=len(stored),
        fingerprint=corpus_fingerprint(stored),
        manifest_not_stored=sorted([*pinned.not_stored, *pinned.other_hash]),
        stored_not_in_manifest=sorted(stored.keys() - {entry.source_url for entry in manifest}),
        strategies=corpus.strategy_params(STRATEGIES),
    )


def _adding_up(totals: dict[str, float], clock: Callable[[], float]) -> Timed:
    """Measures stages as `run_search` does, but adds each one to its total."""

    @contextmanager
    def timed(stage: str) -> Iterator[None]:
        stage_start = clock()
        yield
        totals[stage] = totals.get(stage, 0.0) + (clock() - stage_start) * 1000.0

    return timed


def _search(
    retrieval: RetrievalStore,
    item: GoldenItem,
    strategy: str,
    settings: SearchSettings,
    embedder: Embedder,
    reranker: Reranker | None,
    timed: Timed,
) -> tuple[Rankings, list[int]]:
    """What `search` finds for the question at every stage, and the number of words of each result."""
    request = SearchRequest(
        query=item.question,
        strategy=strategy,
        limit=max(settings.candidates, FIRST_RESULTS),
        rerank=settings.rerank,
        candidates=settings.candidates,
    )
    try:
        candidates = find_candidates(retrieval, request, embedder, timed)
        ranking = order_candidates(candidates, reranker, timed)
    except ModelError as e:
        raise EvaluationError(f"item {item.id}, strategy {strategy}: {e}") from e
    except psycopg.Error as e:
        raise EvaluationError(f"item {item.id}, strategy {strategy}: database error: {' '.join(str(e).split())}") from e
    rankings = Rankings(
        lexical=candidates.lexical,
        semantic=candidates.semantic,
        fused=[f.chunk_id for f in candidates.fused],
        reranked=None if ranking.scores is None else [c.id for c in ranking.chunks],
    )
    return rankings, [len(c.text.split()) for c in ranking.chunks]


# -- eval retrieval: figures over the questions -------------------------------------------------------------------
def _strategy_result(questions: Sequence[QuestionScores], durations_ms: dict[str, float]) -> StrategyResult:
    by_type = {t: [q for q in questions if q.doc_type == t] for t in (*DOC_TYPES, SEVERAL_TYPES)}
    return StrategyResult(
        metrics=_estimates([q.metrics for q in questions]),
        recall_at_10_by_doc_type={
            doc_type: _estimates([{"recall": q.metrics["recall_at_10"]} for q in group])["recall"]
            for doc_type, group in by_type.items()
            if group
        },
        recall_at_10_by_stage=_estimates([q.recall_at_10_by_stage for q in questions]),
        short_result_share=Fraction(
            sum(q.short_first_10 for q in questions), sum(len(q.first_results) for q in questions)
        ),
        median_words_first_10=statistics.median(q.words_first_10 for q in questions),
        ran_out_of_results=sum(q.ran_out_of_results for q in questions),
        questions=tuple(questions),
        durations_ms=durations_ms,
    )


def _estimates(scores: Sequence[Mapping[str, Fraction]]) -> dict[str, Estimate]:
    """The estimate of each score. `scores` has those of every question, with the same names."""
    return bootstrap_intervals({name: [s[name] for s in scores] for name in scores[0]})


def _compare(
    fixed_words: Sequence[QuestionScores], structure_aware: Sequence[QuestionScores], level: float
) -> dict[str, Comparison]:
    differences = {
        name: [s.metrics[name] - f.metrics[name] for f, s in zip(fixed_words, structure_aware, strict=True)]
        for name in COMPARED_METRICS
    }
    estimates = bootstrap_intervals(differences)
    result = {}
    for name, values in differences.items():
        p_value = sign_flip_p_value(values)
        result[name] = Comparison(
            estimate=estimates[name],
            p_value=p_value,
            significant=p_value < level,
            fixed_words_better=sum(v < 0 for v in values),
            structure_aware_better=sum(v > 0 for v in values),
        )
    return result
