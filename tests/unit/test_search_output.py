"""The notices of a search and its text and JSON outputs (spec 003 T10)."""

from __future__ import annotations

import json

import psycopg
import pytest

from offshore_rag.retrieval.output import format_json, format_text
from offshore_rag.retrieval.search import (
    Durations,
    Notice,
    SearchRequest,
    SearchResponse,
    SearchResult,
    run_search,
)
from offshore_rag.retrieval.store import Coverage, NewEmbedding, RetrievalStore, current_config
from tests.conftest import PgSchema, migrate_schema
from tests.support.models import ModelDoubles
from tests.support.retrieval import RetrievalEnv
from tests.support.search import FakeModels, FakeStore, request
from tests.support.structure import FIXED, STRUCTURE

TEXT = "The crane’s boom •  swung\n  “hard” — 45°;\n\nload no. 3 dropped."


# -- notices ------------------------------------------------------------------------------------------------------
def _notices(
    store: RetrievalStore, search: SearchRequest | None = None, truncated: tuple[str, ...] = ()
) -> dict[str, str]:
    doubles = FakeModels([], truncated=set(truncated))
    response = run_search(store, search or request(), doubles.load_embedder, doubles.load_reranker)
    assert len({n.code for n in response.notices}) == len(response.notices)
    return {n.code: n.message for n in response.notices}


def test_ac_003_08_a_complete_search_has_only_the_notice_that_passages_are_not_an_answer() -> None:
    """AC-003-08: that one is always there."""
    notices = _notices(FakeStore(lexical=[1]))

    assert list(notices) == ["passages_not_answer"]
    assert "passages" in notices["passages_not_answer"] and "not an answer" in notices["passages_not_answer"]


def test_ac_003_08_an_empty_lexical_ranking_is_said() -> None:
    """AC-003-08: the results are only the nearest passages by meaning."""
    message = _notices(FakeStore(lexical=[]))["no_lexical_match"]

    assert "No chunk" in message and "words of the query" in message and "by meaning" in message


def test_ac_003_03_a_query_over_the_input_limit_is_said() -> None:
    """AC-003-03: semantic search used only the beginning."""
    message = _notices(FakeStore(lexical=[1]), truncated=("crane",))["query_truncated"]

    assert "emantic search" in message and "beginning" in message


def test_ac_003_06_reranking_off_is_said() -> None:
    """AC-003-06: and which order the results follow."""
    message = _notices(FakeStore(lexical=[1]), request(rerank=False))["rerank_off"]

    assert "off" in message and "fusion" in message


def test_passages_cut_by_the_reranking_model_are_counted() -> None:
    store = FakeStore(lexical=[1], semantic=[1, 2, 3])

    message = _notices(store, request(limit=1), truncated=("LABEL t2", "LABEL t3"))["rerank_truncated"]

    assert "2 of the 3" in message, "every candidate counts, not only the results"


def test_ac_003_10_chunks_without_an_embedding_are_counted() -> None:
    """AC-003-10: chunks and documents."""
    message = _notices(FakeStore(lexical=[1], coverage=Coverage(3, 9, 7, 2, ())))["partial_embeddings"]

    assert "7 chunk(s) of 2 document(s)" in message


@pytest.mark.integration
def test_ac_003_08_a_query_made_only_of_stop_words(postgres: PgSchema, monkeypatch: pytest.MonkeyPatch) -> None:
    """AC-003-08: the chunk does contain these words, so the notice must say that such words are not searched."""
    migrate_schema(postgres)
    [chunk_id] = RetrievalEnv(ModelDoubles(), monkeypatch, pg=postgres).add_document("a", ["What is the of it."])
    with psycopg.connect(postgres.url, autocommit=True) as conn:
        store = RetrievalStore(conn)
        config_id = store.get_or_create_config(current_config())
        store.save_embeddings(config_id, [NewEmbedding(chunk_id, [1.0], False)])

        message = _notices(store, request(query="what is the"))["no_lexical_match"]

    assert "common words" in message and "not searched" in message


# -- output -------------------------------------------------------------------------------------------------------
def _response(results: list[SearchResult], reranking: float | None = 6.0) -> SearchResponse:
    return SearchResponse(
        query="“crane” boom",
        strategy=FIXED,
        reranked=reranking is not None,
        notices=[Notice("passages_not_answer", "Read them."), Notice("rerank_off", "It is off.")],
        results=results,
        durations_ms=Durations(1000.04, 1.26, 2.0, 3.0, 0.01, reranking, 1012.5),
        partial=False,
    )


FIRST = SearchResult(
    rank=1,
    source_url="https://x.test/a.pdf",
    doc_type="panel_report",
    page_start=12,
    page_end=13,
    chunk_id=4711,
    strategy=FIXED,
    section=None,
    text=TEXT,
    found_by=("lexical", "semantic"),
)
SECOND = SearchResult(
    rank=2,
    source_url="https://x.test/b.pdf",
    doc_type="safety_alert",
    page_start=3,
    page_end=3,
    chunk_id=52,
    strategy=STRUCTURE,
    section="17. FINDINGS",
    text="  indented text",
    found_by=("semantic",),
)


def test_ac_003_04_the_text_output_has_every_field_and_the_exact_text() -> None:
    """AC-003-04: the notices first, then one block per result that ends with its text."""
    assert format_text(_response([FIRST, SECOND])) == (
        "Note: Read them.\n"
        "Note: It is off.\n"
        "\n"
        "1. panel_report, pages 12-13\n"
        "   source: https://x.test/a.pdf\n"
        "   chunk: 4711 (strategy fixed_words)\n"
        "   found by: lexical, semantic\n"
        "\n"
        f"{TEXT}\n"
        "\n"
        "2. safety_alert, page 3\n"
        "   source: https://x.test/b.pdf\n"
        "   chunk: 52 (strategy structure_aware)\n"
        "   section: 17. FINDINGS\n"
        "   found by: semantic\n"
        "\n"
        "  indented text"
    )


def test_ac_003_04_the_json_output_has_the_shape_of_the_plan() -> None:
    """AC-003-04: the same results, with the durations in milliseconds and no scores."""
    assert json.loads(format_json(_response([FIRST]))) == {
        "query": "“crane” boom",
        "strategy": "fixed_words",
        "reranked": True,
        "notices": [
            {"code": "passages_not_answer", "message": "Read them."},
            {"code": "rerank_off", "message": "It is off."},
        ],
        "results": [
            {
                "rank": 1,
                "source_url": "https://x.test/a.pdf",
                "doc_type": "panel_report",
                "page_start": 12,
                "page_end": 13,
                "chunk_id": 4711,
                "strategy": "fixed_words",
                "section": None,
                "text": TEXT,
                "found_by": ["lexical", "semantic"],
            }
        ],
        "durations_ms": {
            "model_load": 1000.0,
            "query_embedding": 1.3,
            "lexical": 2.0,
            "semantic": 3.0,
            "fusion": 0.0,
            "reranking": 6.0,
            "total": 1012.5,
        },
    }


def test_ac_003_06_the_reranking_duration_is_null_when_it_is_off() -> None:
    """AC-003-06: null, and not zero."""
    data = json.loads(format_json(_response([FIRST], reranking=None)))

    assert data["reranked"] is False
    assert data["durations_ms"]["reranking"] is None
