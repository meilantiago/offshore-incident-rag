"""Locating chunks in the words of their pages (AC-004-05, AC-004-09; tasks T04 and T90)."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any

import pytest

from offshore_rag.ingestion.chunking import FixedWordChunker
from offshore_rag.ingestion.pdf import PageText
from offshore_rag.ingestion.structure import detect_structure
from offshore_rag.ingestion.structure_aware import StructureAwareChunker
from offshore_rag.ingestion.word_stream import ChunkLocationError, WordStream, locate_chunks, word_stream

FIXED = "fixed_words"
STRUCTURE = "structure_aware"
URL = "https://example.test/a.pdf"

# `structure_aware` removes page 1 and the "For Public Release" line of page 2.
DISTRICT_PAGES = [
    PageText(1, "MMS - FORM 2010\nLease 123", False),
    PageText(
        2,
        "17. INVESTIGATION FINDINGS:\n\nThe crane  boom\nFor Public Release\nfailed at noon.",
        False,
    ),
]
PLAIN_PAGES = [PageText(2, "four five", False), PageText(1, "one two\n\n  three", False)]


@dataclass(frozen=True)
class Chunk:
    text: str
    page_start: int
    ordinal: int = 0
    page_end: int = 1
    chunker: str = FIXED
    source_url: str = URL
    chunker_params: Mapping[str, Any] = field(default_factory=dict)


def _stream(pages: list[PageText], strategy: str = FIXED) -> WordStream:
    return word_stream(pages, detect_structure(pages, "district_report"), strategy)


def _positions(stream: WordStream, *chunks: Chunk) -> list[list[tuple[int, int]]]:
    return [stream.positions[first : last + 1] for first, last in locate_chunks(stream, chunks)]


def test_positions_are_the_page_and_the_index_of_the_word_on_it() -> None:
    stream = _stream(PLAIN_PAGES)

    assert stream.words == ["one", "two", "three", "four", "five"]
    assert stream.positions == [(1, 0), (1, 1), (1, 2), (2, 0), (2, 1)]
    assert _positions(stream, Chunk("three four", 1)) == [[(1, 2), (2, 0)]]


def test_removed_words_are_left_out_of_the_stream_but_counted_in_the_index() -> None:
    kept = _stream(DISTRICT_PAGES, STRUCTURE)
    page_words = DISTRICT_PAGES[1].text.split()

    assert kept.words == ["17.", "INVESTIGATION", "FINDINGS:", "The", "crane", "boom", "failed", "at", "noon."]
    assert all(page == 2 and page_words[i] == w for w, (page, i) in zip(kept.words, kept.positions, strict=True))
    assert _positions(kept, Chunk("boom failed", 2)) == [[(2, 5), (2, 9)]]


def test_fixed_words_uses_every_word_also_of_a_recognized_structure() -> None:
    full = _stream(DISTRICT_PAGES)

    assert full.words == " ".join(p.text for p in DISTRICT_PAGES).split()
    assert _positions(full, Chunk("123 17.", 1)) == [[(1, 5), (2, 0)]]


def test_structure_aware_uses_every_word_when_the_structure_is_not_recognized() -> None:
    pages = [PageText(1, "For Public Release and no numbered field at all.", False)]
    assert detect_structure(pages, "district_report") is None

    assert _stream(pages, STRUCTURE).words == pages[0].text.split()


def test_image_only_pages_have_no_words_in_the_stream() -> None:
    pages = [PageText(1, "one two", False), PageText(2, "7", True), PageText(3, "three", False)]

    assert _stream(pages).positions == [(1, 0), (1, 1), (3, 0)]


def test_chunks_with_the_same_text_get_different_positions() -> None:
    stream = _stream([PageText(1, "stop the pump stop the pump", False)])
    same = [Chunk("stop the pump", 1, 0), Chunk("stop the pump", 1, 1)]

    assert _positions(stream, *same) == [[(1, 0), (1, 1), (1, 2)], [(1, 3), (1, 4), (1, 5)]]


def _overlapping(overlap: int, *texts: str) -> list[Chunk]:
    return [Chunk(text, 1, i, chunker_params={"size": 250, "overlap": overlap}) for i, text in enumerate(texts)]


def test_overlapping_chunks_are_located() -> None:
    stream = _stream(PLAIN_PAGES)

    assert locate_chunks(stream, _overlapping(2, "one two three", "two three four five")) == [(0, 2), (1, 4)]


def test_without_overlap_a_chunk_repeated_inside_the_previous_one_is_placed_after_it() -> None:
    stream = _stream([PageText(1, "x stop the pump y stop the pump z", False)])
    texts = ["x stop the pump y", "stop the pump", "z"]
    expected = [(0, 4), (5, 7), (8, 8)]

    assert locate_chunks(stream, [Chunk(text, 1, i) for i, text in enumerate(texts)]) == expected
    assert locate_chunks(stream, _overlapping(0, *texts)) == expected


def test_with_overlap_a_chunk_is_not_placed_before_the_shared_words() -> None:
    stream = _stream([PageText(1, "a b a b a b a b c", False)])

    assert locate_chunks(stream, _overlapping(2, "a b a b a b", "a b a b c")) == [(0, 5), (4, 8)]
    assert locate_chunks(stream, _overlapping(2, "a b a b a b", "a b")) == [(0, 5), (4, 5)]


def test_chunks_shorter_than_the_overlap_are_located_after_the_start_of_the_previous_one() -> None:
    stream = _stream([PageText(1, "stop now stop now go", False)])

    assert locate_chunks(stream, _overlapping(40, "stop now", "stop now", "go")) == [(0, 1), (2, 3), (4, 4)]


def test_chunks_of_the_fixed_chunker_keep_their_places_in_a_repetitive_text() -> None:
    chunker = FixedWordChunker(size=5, overlap=2)
    pages = [PageText(1, "no " * 14, False)]
    chunks = [
        Chunk(d.text, d.page_start, d.ordinal, d.page_end, chunker_params=chunker.params)
        for d in chunker.chunk(pages, "district_report")
    ]

    assert locate_chunks(_stream(pages), chunks) == [(0, 4), (3, 7), (6, 10), (9, 13)]


def test_a_chunk_that_is_only_inside_the_previous_one_is_an_error_without_overlap() -> None:
    with pytest.raises(ChunkLocationError):
        locate_chunks(_stream(PLAIN_PAGES), [Chunk("one two three", 1, 0), Chunk("two three", 1, 1)])


def test_chunks_of_the_real_chunker_are_located_in_order() -> None:
    drafts = StructureAwareChunker(size_cap=4).chunk(DISTRICT_PAGES, "district_report")
    chunks = [Chunk(d.text, d.page_start, d.ordinal, d.page_end, STRUCTURE) for d in drafts]
    stream = _stream(DISTRICT_PAGES, STRUCTURE)

    spans = locate_chunks(stream, chunks)

    assert [i for first, last in spans for i in range(first, last + 1)] == list(range(len(stream.words)))


@pytest.mark.parametrize(
    "bad",
    [
        pytest.param(Chunk("words of an older version", 1, 1), id="other text"),
        pytest.param(Chunk("four five", 1, 1), id="on another page"),
        pytest.param(Chunk("two three", 9, 1), id="page that does not exist"),
        pytest.param(Chunk("one two", 1, 1), id="only before the previous chunk"),
        pytest.param(Chunk("four five six", 2, 1), id="longer than the pages"),
    ],
)
def test_a_chunk_that_is_not_in_the_pages_is_an_error_that_names_it(bad: Chunk) -> None:
    with pytest.raises(ChunkLocationError) as e:
        locate_chunks(_stream(PLAIN_PAGES), [Chunk("one two three", 1, 0), bad])

    assert e.value.chunk is bad
    for part in (URL, FIXED, "chunk 1 "):
        assert part in str(e.value)
