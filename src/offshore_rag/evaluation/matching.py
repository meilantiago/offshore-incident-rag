"""Golden passages in the words of the stored corpus (plan.md#Passage matching).

Everything is compared by the position of the words, not by text: the same words in another file, or elsewhere in the
same one, are other words. The file is identified by its content hash, so a copy at another URL counts as the same.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from typing import Literal, cast

from offshore_rag.evaluation.golden import GoldenItem, Passage
from offshore_rag.evaluation.store import GoldenChunk, GoldenDocument
from offshore_rag.ingestion.chunking import DocType
from offshore_rag.ingestion.structure import detect_structure
from offshore_rag.ingestion.word_stream import locate_chunks, word_stream

SEVERAL_TYPES = "several"  # the document type of an item with passages of more than one

Position = tuple[str, int, int]  # content hash of the file, page, index of the word on that page
Occurrence = frozenset[Position]  # the words of a passage in one of the places where the page has it
MismatchCause = Literal["document_not_stored", "hash_mismatch", "passage_not_on_page"]


@dataclass(frozen=True)
class Mismatch:
    """An item that cannot be measured on the stored corpus, with its first passage that does not match."""

    item_id: str
    passage: int  # its number in the item, from 1
    source_url: str
    cause: MismatchCause


@dataclass(frozen=True)
class MatchedItem:
    item: GoldenItem
    doc_type: str  # of the documents of its passages, or `several`
    passages: tuple[tuple[Occurrence, ...], ...]  # the occurrences of each passage, at least one


@dataclass(frozen=True)
class Matches:
    """The items that have passages, in the order given: each one is either matched or a mismatch."""

    items: tuple[MatchedItem, ...]
    mismatches: tuple[Mismatch, ...]


def quoted_hashes(items: Iterable[GoldenItem], stored: Mapping[str, str]) -> set[str]:
    """The hashes of the stored documents that the items quote with their current hash. `stored`: hash by URL."""
    return {p.sha256 for item in items for p in item.passages if stored.get(p.source_url) == p.sha256}


def match_items(items: Iterable[GoldenItem], stored: Mapping[str, str], documents: Iterable[GoldenDocument]) -> Matches:
    """Look for every passage on its page. `stored` has the hash of every document by URL, and `documents` the pages
    of those with the `quoted_hashes`."""
    by_url = {d.source_url: d for d in documents}
    matched: list[MatchedItem] = []
    mismatches: list[Mismatch] = []
    for item in items:
        if not item.passages:
            continue
        found: list[tuple[Occurrence, ...]] = []
        for number, passage in enumerate(item.passages, start=1):
            occurrences = _match_passage(passage, stored, by_url)
            if isinstance(occurrences, str):
                mismatches.append(Mismatch(item.id, number, passage.source_url, occurrences))
                break
            found.append(occurrences)
        else:
            doc_types = {by_url[p.source_url].doc_type for p in item.passages}
            doc_type = doc_types.pop() if len(doc_types) == 1 else SEVERAL_TYPES
            matched.append(MatchedItem(item, doc_type, tuple(found)))
    return Matches(tuple(matched), tuple(mismatches))


def _match_passage(
    passage: Passage, stored: Mapping[str, str], by_url: Mapping[str, GoldenDocument]
) -> tuple[Occurrence, ...] | MismatchCause:
    sha256 = stored.get(passage.source_url)
    if sha256 is None:
        return "document_not_stored"
    if sha256 != passage.sha256:
        return "hash_mismatch"
    page_text = next((p.text for p in by_url[passage.source_url].pages if p.number == passage.page), "")
    starts = _run_starts(page_text.split(), passage.text.split())
    if not starts:
        return "passage_not_on_page"
    size = len(passage.text.split())
    return tuple(frozenset((sha256, passage.page, i) for i in range(start, start + size)) for start in starts)


def _run_starts(words: Sequence[str], run: Sequence[str]) -> list[int]:
    """Every index at which `run` appears whole in `words`; two of them may overlap."""
    return [i for i in range(len(words) - len(run) + 1) if words[i : i + len(run)] == run]


def chunk_positions(
    documents: Iterable[GoldenDocument], chunks: Iterable[GoldenChunk]
) -> dict[str, dict[int, frozenset[Position]]]:
    """The words that each chunk holds, by strategy and chunk id. `chunks` are those of the documents, in ordinal order.

    Raises `ChunkLocationError` if a chunk is not in the stored pages: that chunk set was not cut from them.
    """
    sets: dict[tuple[int, str], list[GoldenChunk]] = {}
    for chunk in chunks:
        sets.setdefault((chunk.document_id, chunk.chunker), []).append(chunk)
    strategies = sorted({strategy for _, strategy in sets})
    positions: dict[str, dict[int, frozenset[Position]]] = {strategy: {} for strategy in strategies}
    for document in documents:
        structure = detect_structure(document.pages, cast(DocType, document.doc_type))
        for strategy in strategies:
            chunk_set = sets.get((document.id, strategy), [])
            stream = word_stream(document.pages, structure, strategy)
            for chunk, (first, last) in zip(chunk_set, locate_chunks(stream, chunk_set), strict=True):
                positions[strategy][chunk.id] = frozenset(
                    (document.sha256, page, index) for page, index in stream.positions[first : last + 1]
                )
    return positions


def found_rank(
    occurrences: Iterable[Occurrence], chunk_ids: Iterable[int], positions: Mapping[int, frozenset[Position]]
) -> int | None:
    """The first k at which the first k chunks together hold one whole occurrence of a passage; None if never.

    A chunk without positions is of a document that no golden passage quotes.
    """
    missing = [set(occurrence) for occurrence in occurrences]
    for rank, chunk_id in enumerate(chunk_ids, start=1):
        held = positions.get(chunk_id, frozenset())
        for words in missing:
            words -= held
        if not all(missing):
            return rank
    return None
