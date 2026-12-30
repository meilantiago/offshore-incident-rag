"""Where a chunk is in the words of its document: shared by the structural report (spec 002) and the evaluation of
retrieval (spec 004, plan.md#Passage matching).

A strategy cuts its chunks from a stream of words: the kept ones for `structure_aware` when the structure of the
document is recognized, and every word of the text pages otherwise. A word is identified by its page and its index on
that page, which counts the removed words too, so positions of different strategies can be compared.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Protocol

from offshore_rag.ingestion.pdf import PageText
from offshore_rag.ingestion.structure import DocumentStructure, Line

STRUCTURE_AWARE = "structure_aware"

WordPosition = tuple[int, int]  # page, index of the word on that page


class PlacedChunk(Protocol):
    """What is needed of a stored chunk to locate it, and to name it when it is not in its pages."""

    @property
    def source_url(self) -> str: ...

    @property
    def chunker(self) -> str: ...

    @property
    def chunker_params(self) -> Mapping[str, Any]: ...

    @property
    def ordinal(self) -> int: ...

    @property
    def page_start(self) -> int: ...

    @property
    def page_end(self) -> int: ...

    @property
    def text(self) -> str: ...


class ChunkLocationError(ValueError):
    """A stored chunk whose words are not found in its document's stored pages."""

    def __init__(self, chunk: PlacedChunk) -> None:
        self.chunk = chunk
        super().__init__(
            f"chunk {chunk.ordinal} of {chunk.chunker} in {chunk.source_url} "
            f"(pages {chunk.page_start}-{chunk.page_end}) cannot be located in the stored pages"
        )


@dataclass(frozen=True)
class WordStream:
    words: list[str]
    positions: list[WordPosition]  # of each word
    lines: list[int]  # index of the line of each word in the structure (of the text page, without a structure)
    first_by_page: dict[int, int]  # index in the stream of the first word of each page


def word_stream(pages: Sequence[PageText], structure: DocumentStructure | None, strategy: str) -> WordStream:
    """The words that `strategy` cuts. `structure` is the one detected on these pages, `None` if not recognized."""
    if structure is not None:
        lines = structure.lines
    else:
        lines = [Line(p.number, p.text) for p in sorted(pages, key=lambda p: p.number) if not p.image_only]
    stream = WordStream([], [], [], {})
    words_before: dict[int, int] = {}  # on each page, removed ones included
    for i, line in enumerate(lines):
        words = line.text.split()
        index = words_before.get(line.page, 0)
        words_before[line.page] = index + len(words)
        if line.removed and strategy == STRUCTURE_AWARE:
            continue
        stream.first_by_page.setdefault(line.page, len(stream.words))
        stream.words.extend(words)
        stream.positions.extend((line.page, index + j) for j in range(len(words)))
        stream.lines.extend([i] * len(words))
    return stream


def locate_chunks(stream: WordStream, chunks: Sequence[PlacedChunk]) -> list[tuple[int, int]]:
    """The first and last index in the stream of each chunk of one set, given in ordinal order.

    Each chunk is searched from the first word of its `page_start` and after the end of the previous chunk, minus the
    `overlap` of its parameters (none if they have no such key), but always after the start of the previous one: a chunk
    can be shorter than the overlap. So two chunks with the same text get different places, and a chunk whose text is
    also inside the previous one is not placed there. Raises `ChunkLocationError` on the first one that is not found.
    """
    spans: list[tuple[int, int]] = []
    after = 0
    for chunk in chunks:
        overlap: int = chunk.chunker_params.get("overlap", 0)
        if spans:
            first, last = spans[-1]
            after = max(first + 1, last + 1 - overlap)
        spans.append(_locate(stream, chunk, after))
    return spans


def _locate(stream: WordStream, chunk: PlacedChunk, after: int) -> tuple[int, int]:
    target = chunk.text.split()
    page_first = stream.first_by_page.get(chunk.page_start)
    if target and page_first is not None:
        n = len(target)
        for pos in range(max(page_first, after), len(stream.words) - n + 1):
            if stream.positions[pos][0] != chunk.page_start:
                break  # the first word of a chunk is on its page_start
            if stream.words[pos] == target[0] and stream.words[pos : pos + n] == target:
                return pos, pos + n - 1
    raise ChunkLocationError(chunk)
