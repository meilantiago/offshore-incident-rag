"""Golden passages against the stored corpus (AC-004-01, AC-004-03, AC-004-05, AC-004-07; tasks T05, T06 and T90)."""

from __future__ import annotations

from collections.abc import Sequence

import pytest

from offshore_rag.evaluation.golden import GoldenItem, Passage
from offshore_rag.evaluation.matching import (
    Matches,
    Mismatch,
    Occurrence,
    chunk_positions,
    found_rank,
    match_items,
    quoted_hashes,
)
from offshore_rag.evaluation.store import EvaluationStore, GoldenChunk, GoldenDocument
from offshore_rag.ingestion.pdf import PageText
from offshore_rag.ingestion.word_stream import ChunkLocationError
from tests.conftest import PgSchema, migrate_schema

FIXED, STRUCTURE = "fixed_words", "structure_aware"
SHA_A, SHA_B = "a" * 64, "b" * 64
URL_A, URL_B = "https://example.test/a.pdf", "https://example.test/b.pdf"
PAGE_1 = "The winch  stopped\nand the crew left. The winch stopped again."
PAGE_2 = "Nobody was hurt."


def _document(
    pages: Sequence[str] = (PAGE_1, PAGE_2),
    *,
    document_id: int = 1,
    url: str = URL_A,
    sha: str = SHA_A,
    doc_type: str = "district_report",
) -> GoldenDocument:
    texts = tuple(PageText(n, text, False) for n, text in enumerate(pages, start=1))
    return GoldenDocument(document_id, url, doc_type, sha, texts)


def _passage(text: str, *, page: int = 1, url: str = URL_A, sha: str = SHA_A) -> Passage:
    return Passage(source_url=url, sha256=sha, page=page, text=text)


def _item(*passages: Passage, item_id: str = "item") -> GoldenItem:
    return GoldenItem(id=item_id, question=f"Invented question {item_id}?", passages=passages, unsupported=not passages)


def _match(*passages: Passage, documents: Sequence[GoldenDocument] = (_document(),)) -> Matches:
    return match_items([_item(*passages)], {d.source_url: d.sha256 for d in documents}, documents)


def _run(page: int, first: int, last: int, sha: str = SHA_A) -> frozenset[tuple[str, int, int]]:
    return frozenset((sha, page, i) for i in range(first, last + 1))


# -- items against the corpus (T05) -------------------------------------------------------------------------------
@pytest.mark.parametrize(
    ("passage", "cause"),
    [
        pytest.param(_passage("The winch", url=URL_B), "document_not_stored", id="document not stored"),
        pytest.param(_passage("The winch", sha=SHA_B), "hash_mismatch", id="another hash"),
        pytest.param(_passage("The winch stopped", page=2), "passage_not_on_page", id="on another page"),
        pytest.param(_passage("The winch stopped", page=3), "passage_not_on_page", id="page that does not exist"),
        pytest.param(_passage("The crew left."), "passage_not_on_page", id="words that are not contiguous"),
        pytest.param(_passage("inch stopped"), "passage_not_on_page", id="starts in the middle of a word"),
        pytest.param(_passage("the crew lef"), "passage_not_on_page", id="ends in the middle of a word"),
        pytest.param(_passage("the winch"), "passage_not_on_page", id="another case"),
        pytest.param(_passage("stopped again. Nobody"), "passage_not_on_page", id="goes on to the next page"),
    ],
)
def test_each_cause_of_a_mismatch(passage: Passage, cause: str) -> None:
    result = _match(passage)

    assert result.items == ()
    assert result.mismatches == (Mismatch("item", 1, passage.source_url, cause),)


def test_other_white_space_matches() -> None:
    result = _match(_passage("  winch\tstopped and\n\nthe  crew "))

    [item] = result.items
    assert item.passages == ((_run(1, 1, 5),),)
    assert result.mismatches == ()


def test_a_run_repeated_on_the_page_gives_several_occurrences() -> None:
    [item] = _match(_passage("The winch stopped")).items

    assert item.passages == ((_run(1, 0, 2), _run(1, 7, 9)),)


def test_occurrences_that_overlap_are_all_found() -> None:
    [item] = _match(_passage("no no"), documents=[_document(["no no no"])]).items

    assert item.passages == ((_run(1, 0, 1), _run(1, 1, 2)),)


def test_an_item_with_several_wrong_passages_is_listed_once() -> None:
    result = _match(_passage("The winch"), _passage("not there"), _passage("any", url=URL_B))

    assert result.items == ()
    assert result.mismatches == (Mismatch("item", 2, URL_A, "passage_not_on_page"),)


def test_document_type_of_an_item() -> None:
    documents = [_document(), _document(document_id=2, url=URL_B, sha=SHA_B, doc_type="panel_report")]
    in_a, in_b = _passage("The winch"), _passage("The winch", url=URL_B, sha=SHA_B)
    items = [
        _item(in_a, in_a, item_id="one"),
        _item(in_a, in_b, item_id="two"),
        _item(item_id="unsupported"),
    ]

    result = match_items(items, {URL_A: SHA_A, URL_B: SHA_B}, documents)

    assert [(m.item.id, m.doc_type) for m in result.items] == [("one", "district_report"), ("two", "several")]


# -- rank at which a passage is found (T06) -----------------------------------------------------------------------
LETTERS = "a b c d e f g h i j k l"


def _chunk(
    chunk_id: int, text: str, *, document: GoldenDocument, strategy: str = FIXED, page: int = 1, overlap: int = 0
) -> GoldenChunk:
    params = {"overlap": overlap} if strategy == FIXED else {}
    return GoldenChunk(chunk_id, document.id, document.source_url, strategy, params, chunk_id, page, page, text)


def _occurrences(text: str, document: GoldenDocument, *, page: int = 1) -> tuple[Occurrence, ...]:
    [item] = _match(_passage(text, page=page, url=document.source_url), documents=[document]).items
    return item.passages[0]


def _rank(
    text: str, cuts: Sequence[str], results: Sequence[int], *, page: str = LETTERS, overlap: int = 0
) -> int | None:
    """The rank of a passage in the results, which are numbers of the chunks of `cuts`, from 1."""
    document = _document([page])
    chunks = [_chunk(n, cut, document=document, overlap=overlap) for n, cut in enumerate(cuts, start=1)]
    return found_rank(_occurrences(text, document), results, chunk_positions([document], chunks)[FIXED])


def test_whole_in_one_chunk_is_found_at_the_first_such_chunk() -> None:
    cuts = ["a b c d e", "d e f g h", "i j k l"]  # "d e" is whole in the first two

    assert _rank("d e", cuts, [3, 2, 1], overlap=2) == 2
    assert _rank("d e", cuts, [1, 2, 3], overlap=2) == 1


def test_split_between_two_chunks_is_found_when_the_second_part_arrives() -> None:
    cuts = ["a b c d", "e f g h", "i j k l"]

    assert _rank("c d e f", cuts, [2, 3, 1]) == 3
    assert _rank("c d e f", cuts, [1, 2, 3]) == 2


def test_parts_in_overlapping_chunks_add_up() -> None:
    assert _rank("b c d e f g", ["a b c d e", "d e f g h", "i j k l"], [1, 3, 2], overlap=2) == 3


def test_a_part_that_is_missing_means_not_found() -> None:
    assert _rank("c d e f", ["a b c d", "e f g h", "i j k l"], [1, 3]) is None
    assert _rank("c d e f", ["a b c d", "f g h", "i j k l"], [1, 2, 3]) is None  # no chunk has "e"
    assert _rank("c d", ["a b c d"], []) is None


def test_a_chunk_of_a_document_that_is_not_golden_is_ignored() -> None:
    assert _rank("c d", ["a b c d"], [99, 1]) == 2


def test_parts_of_two_occurrences_do_not_add_up() -> None:
    page = "x lamp stayed on y lamp stayed on z"
    cuts = ["x lamp stayed", "on y", "lamp stayed", "on z"]

    assert _rank("lamp stayed on", cuts, [1, 4], page=page) is None
    assert _rank("lamp stayed on", cuts, [1, 4, 3], page=page) == 3  # the second occurrence is complete
    assert _rank("lamp stayed on", cuts, [1, 4, 2, 3], page=page) == 3  # the first one is


def test_a_chunk_that_repeats_words_of_the_previous_one_holds_its_own() -> None:
    page = "x stop the pump y stop the pump z"
    cuts = ["x stop the pump y", "stop the pump", "z"]

    assert _rank("y stop the pump z", cuts, [1, 2, 3], page=page) == 3


def test_a_word_removed_by_a_strategy_means_not_found_only_in_it() -> None:
    page_2 = "17. INVESTIGATION FINDINGS:\nThe crane\nFor Public Release\nboom failed."
    document = _document(["MMS - FORM 2010", page_2])
    chunks = [
        _chunk(1, " ".join(page_2.split()), document=document, page=2),
        _chunk(2, "17. INVESTIGATION FINDINGS: The crane boom failed.", document=document, strategy=STRUCTURE, page=2),
    ]
    positions = chunk_positions([document], chunks)
    with_header = _occurrences("The crane For Public Release boom", document, page=2)
    after_header = _occurrences("boom failed.", document, page=2)

    assert set(positions) == {FIXED, STRUCTURE}
    assert found_rank(with_header, [1], positions[FIXED]) == 1
    assert found_rank(with_header, [2], positions[STRUCTURE]) is None
    assert found_rank(after_header, [2], positions[STRUCTURE]) == 1


def test_the_same_file_at_another_url_counts_and_the_same_words_in_another_file_do_not() -> None:
    quoted = _document([LETTERS])
    mirror = _document([LETTERS], document_id=2, url=URL_B)
    other = _document([LETTERS], document_id=3, url="https://example.test/c.pdf", sha=SHA_B)
    documents = [quoted, mirror, other]
    chunks = [_chunk(d.id, LETTERS, document=d) for d in documents]
    positions = chunk_positions(documents, chunks)[FIXED]
    occurrences = _occurrences("c d", quoted)

    assert found_rank(occurrences, [3, 2, 1], positions) == 2
    assert found_rank(occurrences, [3], positions) is None


def test_a_chunk_that_is_not_in_its_pages_is_an_error() -> None:
    document = _document([LETTERS])

    with pytest.raises(ChunkLocationError, match=f"{STRUCTURE} in {URL_A}"):
        chunk_positions([document], [_chunk(1, "older text", document=document, strategy=STRUCTURE)])


@pytest.mark.integration
def test_store_reads_the_quoted_files_at_every_url_with_their_chunks(postgres: PgSchema) -> None:
    migrate_schema(postgres)
    for url, sha in ((URL_A, SHA_A), (URL_B, SHA_A), ("https://example.test/c.pdf", SHA_B)):
        document_id = postgres.scalar(
            "INSERT INTO documents (source_url, doc_type, listing_url, sha256, retrieved_at, raw_path, page_count, "
            "image_only) VALUES (%s, 'panel_report', 'https://example.test/list', %s, now(), 'raw/x.pdf', 1, false) "
            "RETURNING id",
            (url, sha),
        )
        postgres.conn.execute(
            "INSERT INTO pages (document_id, page_number, text, char_count, image_only) VALUES (%s, 1, %s, 1, false)",
            (document_id, LETTERS),
        )
        for strategy, params, ordinal, text in (
            (STRUCTURE, '{"size_cap": 250}', 0, LETTERS),
            (FIXED, '{"size": 6, "overlap": 0}', 1, "g h i j k l"),
            (FIXED, '{"size": 6, "overlap": 0}', 0, "a b c d e f"),
        ):
            postgres.conn.execute(
                "INSERT INTO chunks (document_id, chunker, chunker_params, ordinal, page_start, page_end, text, "
                "char_count, word_count) VALUES (%s, %s, %s::jsonb, %s, 1, 1, %s, 1, 1)",
                (document_id, strategy, params, ordinal, text),
            )
    store = EvaluationStore(postgres.conn)
    item = _item(_passage("f g"), _passage("a b", url="https://example.test/c.pdf", sha=SHA_A))

    documents = store.documents_with_hash(quoted_hashes([item], store.document_hashes()))
    chunks = store.chunks([d.id for d in documents])

    assert [(d.source_url, d.sha256, d.doc_type) for d in documents] == [
        (URL_A, SHA_A, "panel_report"),
        (URL_B, SHA_A, "panel_report"),
    ]
    assert [p.text for d in documents for p in d.pages] == [LETTERS, LETTERS]
    in_order = [(FIXED, 0), (FIXED, 1), (STRUCTURE, 0)]
    assert [(c.source_url, c.chunker, c.ordinal) for c in chunks] == [(u, *c) for u in (URL_A, URL_B) for c in in_order]
    params_of = {FIXED: {"size": 6, "overlap": 0}, STRUCTURE: {"size_cap": 250}}
    assert all(c.chunker_params == params_of[c.chunker] for c in chunks)
    fixed = chunk_positions(documents, chunks)[FIXED]
    assert found_rank(_occurrences("f g", documents[0]), [c.id for c in chunks if c.chunker == FIXED], fixed) == 2
