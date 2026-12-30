"""Metrics of one question and the causes of a miss (AC-004-04 to AC-004-07; task T09).

Chunk n holds the words 10n to 10n+9 of page 1 of one file, so a passage is given by its first and last word.
"""

from __future__ import annotations

from collections.abc import Sequence
from fractions import Fraction

import pytest

from offshore_rag.evaluation.golden import GoldenItem, Passage
from offshore_rag.evaluation.matching import MatchedItem, Occurrence, Position, match_items
from offshore_rag.evaluation.metrics import ChunkSet, Miss, QuestionScores, Rankings, score_question
from offshore_rag.evaluation.store import GoldenDocument
from offshore_rag.ingestion.pdf import PageText

F = Fraction
SHA = "a" * 64
CHUNKS = range(1, 61)  # the words 10 to 609 are in a chunk


def _words(first: int, last: int, sha: str = SHA) -> frozenset[Position]:
    return frozenset((sha, 1, i) for i in range(first, last + 1))


def _in(chunk: int) -> tuple[Occurrence, ...]:
    """A passage that is whole in this chunk only."""
    return (_words(10 * chunk + 2, 10 * chunk + 6),)


NOWHERE = (_words(5, 12),)  # its first words are in no chunk, and the others are in chunk 1


def _item(*passages: tuple[Occurrence, ...], doc_type: str = "panel_report") -> MatchedItem:
    quoted = tuple(Passage(source_url="https://x.test/a.pdf", sha256=SHA, page=1, text="any") for _ in passages)
    return MatchedItem(GoldenItem(id="item", question="Invented?", passages=quoted), doc_type, passages)


def _score(
    item: MatchedItem,
    results: Sequence[int],
    *,
    lexical: Sequence[int] | None = None,
    semantic: Sequence[int] = (),
    fused: Sequence[int] | None = None,
    rerank: bool = True,
    words: Sequence[int] | None = None,
    truncated: Sequence[int] = (),
) -> QuestionScores:
    """By default the lexical search found the results in their final order, and each one has 10 words."""
    fused = results if fused is None else fused
    rankings = Rankings(
        lexical=results if lexical is None else lexical,
        semantic=semantic,
        fused=fused,
        reranked=results if rerank else None,
    )
    chunk_set = ChunkSet({n: _words(10 * n, 10 * n + 9) for n in CHUNKS}, frozenset(truncated))
    return score_question(item, rankings, [10] * len(results) if words is None else words, chunk_set)


# -- recall and MRR -----------------------------------------------------------------------------------------------
@pytest.mark.parametrize(
    ("passages", "ranks", "recall_at_5", "recall_at_10", "mrr"),
    [
        pytest.param([_in(1)], (1,), 1, 1, 1, id="first"),
        pytest.param([_in(5)], (5,), 1, 1, F(1, 5), id="fifth"),
        pytest.param([_in(6)], (6,), 0, 1, F(1, 6), id="sixth"),
        pytest.param([_in(10)], (10,), 0, 1, F(1, 10), id="tenth"),
        pytest.param([_in(11)], (11,), 0, 0, 0, id="eleventh"),
        pytest.param([_in(40)], (None,), 0, 0, 0, id="not returned"),
        pytest.param([_in(8), _in(3), _in(12)], (8, 3, 12), F(1, 3), F(2, 3), F(1, 3), id="several"),
        pytest.param([_in(40), NOWHERE], (None, None), 0, 0, 0, id="none of several"),
        pytest.param([(_words(28, 73),)], (7,), 0, 1, F(1, 7), id="split between the chunks 2 to 7"),
        pytest.param([(*_in(9), *_in(4))], (4,), 1, 1, F(1, 4), id="printed twice"),
    ],
)
def test_ac_004_04_recall_and_mrr_worked_out_by_hand(
    passages: list[tuple[Occurrence, ...]],
    ranks: tuple[int | None, ...],
    recall_at_5: Fraction,
    recall_at_10: Fraction,
    mrr: Fraction,
) -> None:
    """AC-004-04, AC-004-05: the result number n is the chunk n, and there are 20."""
    scores = _score(_item(*passages), range(1, 21))

    assert scores.found_ranks == ranks
    assert scores.metrics["recall_at_5"] == recall_at_5
    assert scores.metrics["recall_at_10"] == recall_at_10
    assert scores.metrics["mrr_at_10"] == mrr
    assert set(scores.metrics) == {"recall_at_5", "recall_at_10", "mrr_at_10", "recall_at_equal_text"}


def test_ac_004_04_the_results_are_identified_and_described() -> None:
    """AC-004-04, AC-004-07: the first ten, their words, and how many have 18 words or fewer."""
    words = [100, 17, 18, 19, 1, 30, 30, 30, 30, 30, 5, 5]

    scores = _score(_item(_in(3)), range(1, 13), words=words)

    assert scores.item_id == "item"
    assert scores.first_results == tuple(range(1, 11))
    assert scores.words_first_10 == 305
    assert scores.short_first_10 == 3


# -- equal text ---------------------------------------------------------------------------------------------------
@pytest.mark.parametrize(
    ("words", "read", "ran_out"),
    [
        pytest.param([2000, 600, 100], 1, False, id="stops at the first that does not fit"),
        pytest.param([2000, 500, 200], 2, False, id="exactly 2500 fit"),
        pytest.param([2501, 1, 1], 0, False, id="the first does not fit"),
        pytest.param([1000, 1000, 499], 3, True, id="one word short"),
        pytest.param([1000, 1000, 500], 3, False, id="exactly 2500 in all"),
        pytest.param([], 0, True, id="no results"),
    ],
)
def test_ac_004_06_equal_text_reads_whole_results_up_to_2500_words(words: list[int], read: int, ran_out: bool) -> None:
    """AC-004-06: one passage in each of the results 1 to 3, so the recall says how many were read."""
    scores = _score(_item(_in(1), _in(2), _in(3)), range(1, len(words) + 1), words=words)

    assert scores.metrics["recall_at_equal_text"] == F(read, 3)
    assert scores.ran_out_of_results is ran_out


def test_ac_004_06_equal_text_can_read_more_than_ten_results() -> None:
    """AC-004-06: 20 results of 125 words are 2,500."""
    scores = _score(_item(_in(20), _in(21)), range(1, 25), words=[125] * 24)

    assert scores.metrics["recall_at_equal_text"] == F(1, 2)
    assert scores.metrics["recall_at_10"] == 0


# -- stages and causes --------------------------------------------------------------------------------------------
def test_ac_004_07_recall_at_10_of_each_stage() -> None:
    """AC-004-07: each list on its own."""
    scores = _score(
        _item(_in(1), _in(2), _in(3), _in(4)),
        [4, 3, *range(30, 38), 2, 1],
        lexical=[1],
        semantic=[1, 2, 4],
        fused=[*range(30, 39), 2, 3, 4],
    )

    assert scores.recall_at_10_by_stage == {
        "lexical": F(1, 4),
        "semantic": F(3, 4),
        "fused": F(1, 4),
        "reranked": F(2, 4),
    }
    assert scores.metrics["recall_at_10"] == F(2, 4)


def test_ac_004_07_without_reranking_there_is_no_such_stage() -> None:
    """AC-004-07: and the results are those of the fusion."""
    scores = _score(_item(_in(2)), [1, 2], semantic=[2], rerank=False)

    assert set(scores.recall_at_10_by_stage) == {"lexical", "semantic", "fused"}
    assert scores.found_ranks == (2,)


def test_ac_004_07_each_miss_has_one_cause() -> None:
    """AC-004-07: a passage found in the first ten is not listed, and passages count from 1."""
    item = _item(_in(1), NOWHERE, _in(40), _in(11), _in(50))

    scores = _score(item, range(1, 13), lexical=[*range(1, 13), 50], semantic=[3])

    assert scores.missed == (
        Miss(2, "in_no_chunk", embedded_in_part=False),
        Miss(3, "not_a_candidate", embedded_in_part=False),
        Miss(4, "ranked_lower", embedded_in_part=False),  # it is at 11
        Miss(5, "ranked_lower", embedded_in_part=False),  # the fusion cut it
    )
    assert scores.found_ranks == (1, None, None, 11, None)


def test_ac_004_07_the_two_searches_together_can_hold_a_split_passage() -> None:
    """AC-004-07: one half among the lexical candidates and the other among the semantic ones is `ranked_lower`; one
    half alone is `not_a_candidate`."""
    split = _item((_words(406, 413),))  # chunks 40 and 41

    both = _score(split, [1], lexical=[1, 40], semantic=[41])
    half = _score(split, [1], lexical=[1, 40], semantic=[2])

    assert [m.cause for m in both.missed] == ["ranked_lower"]
    assert [m.cause for m in half.missed] == ["not_a_candidate"]


@pytest.mark.parametrize(
    ("truncated", "expected"),
    [([41], True), ([39, 42], False), ([99], False)],
    ids=["a part of it", "other chunks", "a chunk of a document that is not quoted"],
)
def test_ac_004_07_a_miss_says_whether_its_chunk_was_embedded_in_part(truncated: list[int], expected: bool) -> None:
    """AC-004-07: any chunk that holds part of the passage counts."""
    scores = _score(_item((_words(406, 413),)), [1], truncated=truncated)

    assert scores.missed == (Miss(1, "not_a_candidate", embedded_in_part=expected),)


# -- document types -----------------------------------------------------------------------------------------------
def test_ac_004_04_a_question_with_passages_of_several_document_types() -> None:
    """AC-004-04: it is one question of the type `several`, with the share of all its passages."""
    page = PageText(1, " ".join(f"w{i}" for i in range(30)), False)
    documents = [
        GoldenDocument(n, f"https://x.test/{n}.pdf", doc_type, str(n) * 64, (page,))
        for n, doc_type in ((1, "district_report"), (2, "safety_alert"))
    ]
    passages = tuple(Passage(source_url=d.source_url, sha256=d.sha256, page=1, text="w12 w13") for d in documents)
    item = GoldenItem(id="two-types", question="Invented?", passages=passages)
    [matched] = match_items([item], {d.source_url: d.sha256 for d in documents}, documents).items
    chunk_set = ChunkSet({d.id: _words(0, 29, d.sha256) for d in documents}, frozenset())

    scores = score_question(matched, Rankings([2], [], [2], [2]), [30], chunk_set)

    assert (scores.item_id, scores.doc_type) == ("two-types", "several")
    assert scores.found_ranks == (None, 1)
    assert scores.metrics["recall_at_10"] == F(1, 2)
    assert scores.missed == (Miss(1, "not_a_candidate", embedded_in_part=False),)


def test_a_result_without_its_number_of_words_is_an_error() -> None:
    with pytest.raises(ValueError, match="words"):
        _score(_item(_in(1)), [1, 2], words=[10])
