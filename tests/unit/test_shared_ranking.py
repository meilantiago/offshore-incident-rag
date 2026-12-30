"""`find_candidates` and `order_candidates`, which `search` and the evaluation share (AC-004-04; task T08)."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager

import pytest
from structlog.testing import capture_logs

from offshore_rag.retrieval.search import (
    Candidates,
    FusedChunk,
    Ranking,
    SearchRequest,
    find_candidates,
    order_candidates,
)
from tests.support.search import FakeModels, FakeStore, request, run

LEXICAL = [5, 4, 30, 31, 32, 33]
SEMANTIC = [*range(1, 30)]
SCORES = {"LABEL t20": 3.0, "LABEL t4": 2.0, "LABEL t31": 2.0, "LABEL t1": -1.0}


def _store() -> FakeStore:
    return FakeStore(lexical=LEXICAL, semantic=SEMANTIC)


@contextmanager
def _untimed(stage: str) -> Iterator[None]:
    yield


def _shared(store: FakeStore, search: SearchRequest) -> tuple[Candidates, Ranking]:
    doubles = FakeModels(store.events, SCORES)
    candidates = find_candidates(store, search, doubles, _untimed)
    return candidates, order_candidates(candidates, doubles if search.rerank else None, _untimed)


@pytest.mark.parametrize("rerank", [True, False])
def test_ac_004_04_both_functions_give_the_order_of_run_search(rerank: bool) -> None:
    """AC-004-04: the evaluation measures the results that `search` returns."""
    search = request(rerank=rerank, limit=50)

    _, ranking = _shared(_store(), search)

    ids = [c.id for c in ranking.chunks]
    assert ids == [r.chunk_id for r in run(_store(), search, SCORES).results]
    assert ids[:3] == ([20, 4, 31] if rerank else [5, 4, 1])
    assert len(ids) == len(set(LEXICAL + SEMANTIC))
    assert (ranking.scores is not None) is rerank


@pytest.mark.parametrize("rerank", [True, False])
@pytest.mark.parametrize("candidates", [50, 15, 3])
def test_ac_004_04_the_first_ten_do_not_change_with_the_limit_of_the_evaluation(rerank: bool, candidates: int) -> None:
    """AC-004-04: `search` has a limit of 10 and the evaluation asks for max(SEARCH_CANDIDATES, 10)."""
    default = request(rerank=rerank, candidates=candidates, limit=10)
    longer = request(rerank=rerank, candidates=candidates, limit=max(candidates, 10))

    _, ranking = _shared(_store(), longer)

    assert [c.id for c in ranking.chunks[:10]] == [r.chunk_id for r in run(_store(), default, SCORES).results]


def test_ac_004_04_the_candidates_keep_every_stage() -> None:
    """AC-004-04: both rankings, their fusion cut to the candidate count, and its chunks in that order."""
    store = FakeStore(lexical=[1, 2, 3], semantic=[4, 5, 6])

    candidates, _ = _shared(store, request(candidates=3, limit=3))

    assert (candidates.lexical, candidates.semantic) == ([1, 2, 3], [4, 5, 6])
    assert candidates.fused == [FusedChunk(1, ("lexical",)), FusedChunk(4, ("semantic",)), FusedChunk(2, ("lexical",))]
    assert [c.id for c in candidates.chunks] == [1, 4, 2]


def test_ac_004_04_they_leave_the_snapshot_the_models_and_the_log_to_the_caller() -> None:
    """AC-004-04: the evaluation calls them for every question, inside one snapshot and with models loaded once."""
    store = _store()
    stages: list[str] = []

    @contextmanager
    def timed(stage: str) -> Iterator[None]:
        stages.append(stage)
        yield

    doubles = FakeModels(store.events)
    with capture_logs() as logs:
        order_candidates(find_candidates(store, request(), doubles, timed), doubles, timed)

    assert store.events == ["embed query", "lexical", "semantic", "chunks", "rerank"]
    assert stages == ["query_embedding", "lexical", "semantic", "fusion", "reranking"]
    assert logs == []
