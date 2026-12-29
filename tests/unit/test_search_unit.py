"""`fuse` and `run_search`: checks, candidate count, order, reranking and timings (spec 003 T09)."""

from __future__ import annotations

from dataclasses import replace
from typing import Any

import pytest

from offshore_rag.retrieval import models
from offshore_rag.retrieval.models import ModelError
from offshore_rag.retrieval.search import (
    CoverageError,
    FusedChunk,
    InvalidSearchError,
    SearchResponse,
    fuse,
    run_search,
)
from offshore_rag.retrieval.store import Coverage, EmbeddingConfig
from tests.support.search import COMPLETE, FakeModels, FakeStore, request, run
from tests.support.structure import FIXED, STRUCTURE

OLDER = EmbeddingConfig("org/older", "e" * 40, "text/1", 8)


def _ids(response: SearchResponse) -> list[int]:
    return [r.chunk_id for r in response.results]


# -- fuse ---------------------------------------------------------------------------------------------------------
def test_ac_003_05_fuse_adds_the_reciprocal_ranks_of_both_lists() -> None:
    """AC-003-05: second and third in both lists beats first in only one; each chunk keeps the lists it is in."""
    assert fuse([10, 20, 30], [40, 30, 20]) == [
        FusedChunk(20, ("lexical", "semantic")),  # 1/62 + 1/63, tied with 30: lower id first
        FusedChunk(30, ("lexical", "semantic")),
        FusedChunk(10, ("lexical",)),  # 1/61, tied with 40
        FusedChunk(40, ("semantic",)),
    ]


def test_ac_003_05_the_first_of_both_lists_is_first() -> None:
    """AC-003-05: also when its id is the highest."""
    assert fuse([9, 1, 2], [9, 2, 1])[0] == FusedChunk(9, ("lexical", "semantic"))


def test_fuse_with_one_list_or_none() -> None:
    assert fuse([], [3, 1]) == [FusedChunk(3, ("semantic",)), FusedChunk(1, ("semantic",))]
    assert fuse([3, 1], []) == [FusedChunk(3, ("lexical",)), FusedChunk(1, ("lexical",))]
    assert fuse([], []) == []


# -- request ------------------------------------------------------------------------------------------------------
@pytest.mark.parametrize(
    ("change", "message"),
    [
        ({"query": ""}, "query"),
        ({"query": " \t\n"}, "query"),
        ({"limit": 0}, "limit.* 0"),
        ({"limit": -1}, "limit.* -1"),
        ({"strategy": "by_magic"}, f"strategy by_magic .*{FIXED}, {STRUCTURE}"),
    ],
)
def test_ac_003_09_an_invalid_request_cannot_be_built(change: dict[str, Any], message: str) -> None:
    """AC-003-09: so it can reach neither the database nor a model."""
    with pytest.raises(InvalidSearchError, match=message):
        request(**change)


@pytest.mark.parametrize(("candidates", "limit", "expected"), [(50, 10, 50), (5, 10, 10), (1, 1, 1)])
def test_the_candidate_count_is_never_below_the_limit(candidates: int, limit: int, expected: int) -> None:
    store = FakeStore(semantic=range(1, 101))

    response = run(store, request(candidates=candidates, limit=limit))

    assert store.limits == [expected, expected]
    assert len(response.results) == limit


# -- coverage -----------------------------------------------------------------------------------------------------
@pytest.mark.parametrize(
    ("coverage", "parts"),
    [
        pytest.param(Coverage(0, 0, 0, 0, ()), ["empty", "offshore-rag ingest"], id="empty corpus"),
        pytest.param(Coverage(3, 0, 0, 0, ()), ["no chunks", FIXED, "offshore-rag rechunk"], id="no chunks"),
        pytest.param(
            Coverage(3, 9, 9, 3, (OLDER,)),
            [
                "another configuration",
                *(OLDER.model, OLDER.revision, OLDER.text_form),
                *(models.EMBEDDING_MODEL.model, models.EMBEDDING_MODEL.revision, models.TEXT_FORM),
                "offshore-rag embed",
            ],
            id="another configuration",
        ),
        pytest.param(Coverage(3, 9, 9, 3, ()), ["no embeddings", FIXED, "offshore-rag embed"], id="no embeddings"),
    ],
)
def test_ac_003_10_a_strategy_that_cannot_be_searched_is_an_error(coverage: Coverage, parts: list[str]) -> None:
    """AC-003-10: the error says which state it is and the step that fixes it, before any model is loaded."""
    store = FakeStore(coverage=coverage)

    with pytest.raises(CoverageError) as caught:
        run(store, request())

    for part in parts:
        assert part in str(caught.value)
    assert store.events == ["begin", "coverage"]


def test_ac_003_10_partial_embeddings_give_results_and_a_warning() -> None:
    """AC-003-10: also when there are embeddings of another configuration for the rest."""
    partial = run(FakeStore(coverage=Coverage(3, 9, 7, 2, (OLDER,))), request())
    complete = run(FakeStore(coverage=replace(COMPLETE, other_configs=(OLDER,))), request())

    assert partial.partial and partial.results
    [message] = [n.message for n in partial.notices if n.code == "partial_embeddings"]
    assert "7 chunk(s)" in message and "2 document(s)" in message and "offshore-rag embed" in message
    assert not complete.partial and "partial_embeddings" not in {n.code for n in complete.notices}


# -- order of the steps and of the results ------------------------------------------------------------------------
def test_the_steps_run_in_the_order_of_the_plan_with_every_read_in_one_snapshot() -> None:
    store = FakeStore(lexical=[2])
    run(store, request())
    assert store.events == [
        *("begin", "coverage", "load embedder", "load reranker"),
        *("embed query", "lexical", "semantic", "chunks", "end", "rerank"),
    ]

    store = FakeStore(lexical=[2])
    run(store, request(rerank=False))
    assert not {"load reranker", "rerank"} & set(store.events), "the reranking model is not needed"


def test_ac_003_06_reranking_orders_by_score_and_ties_keep_the_fusion_order() -> None:
    """AC-003-06: the highest score first, over the searchable text of each candidate."""
    store = FakeStore(lexical=[5, 4], semantic=[3, 2, 1])
    fused = [3, 5, 2, 4, 1]
    doubles = FakeModels(store.events, {"LABEL t1": 2.0, "LABEL t4": -1.0})

    response = run_search(store, request(), doubles.load_embedder, doubles.load_reranker)

    assert doubles.passages == [f"LABEL t{i}" for i in fused]
    assert _ids(response) == [1, 3, 5, 2, 4]
    assert response.reranked is True
    assert [r.rank for r in response.results] == [1, 2, 3, 4, 5]
    assert response.results[2].found_by == ("lexical",)
    assert response.results[2].text == "t5", "the text shown has no label"


def test_ac_003_06_without_reranking_the_fusion_order_stays() -> None:
    """AC-003-06: cut to the limit."""
    store = FakeStore(lexical=[5, 4], semantic=[3, 2, 1])

    response = run(store, request(rerank=False, limit=4), {"LABEL t1": 2.0})

    assert _ids(response) == [3, 5, 2, 4]
    assert response.reranked is False


def test_fused_chunks_beyond_the_candidate_count_are_dropped() -> None:
    """Both lists together hold up to twice the candidate count: only the best of the fusion are reranked."""
    store = FakeStore(lexical=[1, 2, 3], semantic=[4, 5, 6])
    doubles = FakeModels(store.events, {"LABEL t6": 9.0})

    response = run_search(store, request(candidates=3, limit=3), doubles.load_embedder, doubles.load_reranker)

    assert doubles.passages == ["LABEL t1", "LABEL t4", "LABEL t2"]
    assert _ids(response) == [1, 4, 2]


# -- models and timings -------------------------------------------------------------------------------------------
@pytest.mark.parametrize("event", ["load embedder", "load reranker", "embed query", "rerank"])
def test_ac_003_11_a_model_failure_ends_the_search(event: str) -> None:
    """AC-003-11: there is no fallback to a partial search."""
    store = FakeStore(lexical=[1])
    doubles = FakeModels(store.events, fails=event)

    with pytest.raises(ModelError, match="told to fail"):
        run_search(store, request(), doubles.load_embedder, doubles.load_reranker)

    assert store.events[-1] == event


def test_ac_003_04_every_stage_is_timed_in_milliseconds() -> None:
    """AC-003-04: each stage has its own duration, and the total covers also what is in no stage."""
    now = 0.0
    seconds = {
        **{"coverage": 0.5, "load embedder": 1.0, "load reranker": 2.0, "embed query": 0.004},
        **{"lexical": 0.008, "semantic": 0.016, "chunks": 0.25, "rerank": 0.032},
    }

    def advance(name: str) -> None:
        nonlocal now
        now += seconds[name]

    def durations(rerank: bool) -> Any:
        store = FakeStore(lexical=[1])
        store.on_read = advance
        doubles = FakeModels(store.events, on_call=advance)
        search = request(rerank=rerank)
        return run_search(store, search, doubles.load_embedder, doubles.load_reranker, lambda: now).durations_ms

    on = durations(rerank=True)
    assert on.model_load == pytest.approx(3000)
    assert (on.query_embedding, on.lexical, on.semantic) == pytest.approx((4, 8, 16))
    assert (on.fusion, on.reranking) == pytest.approx((0, 32))
    assert on.total == pytest.approx(1000 * sum(seconds.values()))
    off = durations(rerank=False)
    assert off.reranking is None
    assert off.model_load == pytest.approx(1000)
