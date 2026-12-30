"""Metrics of one question in one strategy, and why a passage was missed (plan.md#Metrics).

Pure functions. The scores are exact fractions: `stats.py` averages them over the questions.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from collections.abc import Set as AbstractSet
from dataclasses import dataclass
from fractions import Fraction
from typing import Literal

from offshore_rag.evaluation.matching import MatchedItem, Occurrence, Position, found_rank

FIRST_RESULTS = 10  # what `search` returns by default, and the depth of recall@10 and MRR@10
EQUAL_TEXT_WORDS = 2500  # ten full `fixed_words` chunks
SHORT_RESULT_WORDS = 18  # at this size or less, chunks are mostly empty form fields (spec 003, question 9)

MissCause = Literal["in_no_chunk", "not_a_candidate", "ranked_lower"]


@dataclass(frozen=True)
class ChunkSet:
    """The chunks of one strategy that belong to the quoted documents."""

    positions: Mapping[int, frozenset[Position]]  # the words that each chunk holds, by chunk id
    truncated: AbstractSet[int]  # ids of the chunks over the input limit of the embedding model


@dataclass(frozen=True)
class Rankings:
    """The chunk ids of each stage of one search, best first."""

    lexical: Sequence[int]
    semantic: Sequence[int]
    fused: Sequence[int]
    reranked: Sequence[int] | None  # None when reranking is off

    @property
    def results(self) -> Sequence[int]:
        return self.fused if self.reranked is None else self.reranked


@dataclass(frozen=True)
class Miss:
    """A passage that is not found in the first ten results."""

    passage: int  # its number in the item, from 1
    cause: MissCause
    embedded_in_part: bool  # a chunk that holds part of it was over the input limit of the embedding model


@dataclass(frozen=True)
class QuestionScores:
    item_id: str
    doc_type: str  # of its passages, or `several`
    found_ranks: tuple[int | None, ...]  # of each passage in all the results; None if never found
    metrics: dict[str, Fraction]
    recall_at_10_by_stage: dict[str, Fraction]
    missed: tuple[Miss, ...]
    first_results: tuple[int, ...]  # chunk ids
    words_first_10: int
    short_first_10: int  # how many of the first results have `SHORT_RESULT_WORDS` or fewer
    ran_out_of_results: bool  # all the results together have fewer than `EQUAL_TEXT_WORDS`


def score_question(
    matched: MatchedItem, rankings: Rankings, result_words: Sequence[int], chunk_set: ChunkSet
) -> QuestionScores:
    """`result_words` has the number of words of each of `rankings.results`."""
    results = rankings.results
    if len(result_words) != len(results):
        raise ValueError(f"{len(results)} results, but the number of words of {len(result_words)}")
    ranks = _found_ranks(matched, results, chunk_set)
    stages = {"lexical": rankings.lexical, "semantic": rankings.semantic, "fused": rankings.fused}
    if rankings.reranked is not None:
        stages["reranked"] = rankings.reranked
    first_words = result_words[:FIRST_RESULTS]
    return QuestionScores(
        item_id=matched.item.id,
        doc_type=matched.doc_type,
        found_ranks=ranks,
        metrics={
            "recall_at_5": _recall(ranks, 5),
            "recall_at_10": _recall(ranks, FIRST_RESULTS),
            "mrr_at_10": _reciprocal_rank(ranks, FIRST_RESULTS),
            "recall_at_equal_text": _recall(ranks, _results_that_fit(result_words, EQUAL_TEXT_WORDS)),
        },
        recall_at_10_by_stage={
            stage: _recall(_found_ranks(matched, ranking, chunk_set), FIRST_RESULTS)
            for stage, ranking in stages.items()
        },
        missed=tuple(
            _miss(number, occurrences, rankings, chunk_set)
            for number, (occurrences, rank) in enumerate(zip(matched.passages, ranks, strict=True), start=1)
            if not _within(rank, FIRST_RESULTS)
        ),
        first_results=tuple(results[:FIRST_RESULTS]),
        words_first_10=sum(first_words),
        short_first_10=sum(words <= SHORT_RESULT_WORDS for words in first_words),
        ran_out_of_results=sum(result_words) < EQUAL_TEXT_WORDS,
    )


def _found_ranks(matched: MatchedItem, chunk_ids: Sequence[int], chunk_set: ChunkSet) -> tuple[int | None, ...]:
    return tuple(found_rank(occurrences, chunk_ids, chunk_set.positions) for occurrences in matched.passages)


def _within(rank: int | None, k: int) -> bool:
    return rank is not None and rank <= k


def _recall(ranks: Sequence[int | None], k: int) -> Fraction:
    """The share of the passages found at rank k or before."""
    return Fraction(sum(_within(rank, k) for rank in ranks), len(ranks))


def _reciprocal_rank(ranks: Sequence[int | None], k: int) -> Fraction:
    """1 / the rank at which the first passage is found, or 0 if none is found in the first k."""
    first = min((rank for rank in ranks if rank is not None), default=None)
    return Fraction(1, first) if first is not None and first <= k else Fraction(0)


def _results_that_fit(result_words: Sequence[int], limit: int) -> int:
    """How many leading results stay within the limit. Reading stops at the first one that does not fit."""
    total = 0
    for read, words in enumerate(result_words):
        total += words
        if total > limit:
            return read
    return len(result_words)


def _miss(number: int, occurrences: Sequence[Occurrence], rankings: Rankings, chunk_set: ChunkSet) -> Miss:
    positions = chunk_set.positions
    cause: MissCause
    if found_rank(occurrences, positions, positions) is None:
        cause = "in_no_chunk"
    elif found_rank(occurrences, [*rankings.lexical, *rankings.semantic], positions) is None:
        cause = "not_a_candidate"
    else:
        cause = "ranked_lower"
    embedded_in_part = any(
        not occurrence.isdisjoint(positions.get(chunk_id, ()))
        for chunk_id in chunk_set.truncated
        for occurrence in occurrences
    )
    return Miss(number, cause, embedded_in_part)
