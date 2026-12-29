"""AC-003-03, AC-003-04, AC-003-07, AC-003-08: what `offshore-rag search` returns and says about it."""

from __future__ import annotations

import re
from typing import Any

import pytest

from tests.support.ingest import EXIT_OK, CliRun, assert_exit
from tests.support.retrieval import (
    JSON_KEYS,
    STAGES,
    RetrievalEnv,
    Seed,
    assert_notice_in_text,
    found_by,
    notice,
    notice_codes,
    result_ids,
)
from tests.support.structure import FIXED, STRUCTURE

pytestmark = pytest.mark.integration

SHORT = "The crew inspected the crane."
LONG = " ".join(f"word{i}" for i in range(30))  # over the limit of 20 words given to the double


# -- AC-003-03 --------------------------------------------------------------------------------------------------
def test_ac_003_03_word_beyond_the_limit_is_found_by_lexical_search(env: RetrievalEnv) -> None:
    """AC-003-03: the part of a chunk that did not fit the embedding model is still searchable by its words."""
    env.models.input_limit = 20
    [_, long_id] = env.add_document("a", [SHORT, f"{LONG} turnbuckle"])
    assert_exit(env.embed(), EXIT_OK)

    payload = env.search_json("turnbuckle")

    assert "lexical" in found_by(payload)[long_id]


def test_ac_003_03_query_over_the_limit_is_reported(env: RetrievalEnv) -> None:
    """AC-003-03: `search` states that semantic search used only the beginning of a query over the limit."""
    env.models.input_limit = 20
    env.add_document("a", [SHORT, "The boom was lowered."])
    assert_exit(env.embed(), EXIT_OK)
    long_query = "crane " + LONG

    payload = env.search_json(long_query)
    text = env.search(long_query)

    assert "query_truncated" in notice_codes(payload)
    assert payload["results"]
    assert_exit(text, EXIT_OK)
    assert_notice_in_text(text, payload, "query_truncated")
    assert "query_truncated" not in notice_codes(env.search_json("crane")), "a short query is used whole"


# -- AC-003-04 --------------------------------------------------------------------------------------------------
TRICKY = "The crane’s boom •  swung\n  “hard” — 45° to the left;\n\nload no. 3 dropped."


def _search_corpus(env: RetrievalEnv) -> None:
    """14 `fixed_words` and 4 `structure_aware` chunks in three documents of different types, with embeddings."""
    env.add_document(
        "panel", [Seed(f"Panel note {i}: the crane was idle.", pages=(20 + i, 21 + i)) for i in range(5)],
        doc_type="panel_report",
    )  # fmt: skip
    env.add_document(
        "alert", [*(f"Alert note {i}: check the crane." for i in range(4)), Seed(TRICKY, pages=(12, 13))],
        doc_type="safety_alert",
    )  # fmt: skip
    env.add_document("district", ["The boom moved a load.", *(f"Crane finding {i}." for i in range(3))])
    env.add_document(
        "district",
        [
            Seed("The crane operator left the cab.", "17. INVESTIGATION FINDINGS", (2, 3)),
            Seed("Crane inspection was overdue.", "18. PROBABLE CAUSE", (3, 3)),
            Seed("MMS means Minerals Management Service.", "acronyms", (4, 4)),
            Seed("Report on a crane incident.", "preamble", (1, 1)),
        ],
        chunker=STRUCTURE,
    )
    assert_exit(env.embed(), EXIT_OK)


def _stored(env: RetrievalEnv) -> dict[int, dict[str, Any]]:
    names = ("chunk_id", "source_url", "doc_type", "page_start", "page_end", "strategy", "section", "text")
    rows = env.db.rows(
        "SELECT c.id, d.source_url, d.doc_type, c.page_start, c.page_end, c.chunker, c.section, c.text "
        "FROM chunks c JOIN documents d ON d.id = c.document_id"
    )
    return {row[0]: dict(zip(names, row, strict=True)) for row in rows}


def _blocks(run: CliRun, results: list[dict[str, Any]]) -> list[str]:
    """What the text output prints before the text of each result, in order (the text closes each block)."""
    blocks, position = [], 0
    for r in results:
        start = run.stdout.find(r["text"], position)
        assert start >= 0, f"result {r['rank']} is missing, out of order or altered\n{run.describe()}"
        blocks.append(run.stdout[position:start])
        position = start + len(r["text"])
    assert run.stdout[position:].strip() == "", f"text after the last result\n{run.describe()}"
    return blocks


def test_ac_003_04_json_results_match_the_stored_chunks(env: RetrievalEnv) -> None:
    """AC-003-04: 10 results by default or at most the requested number, best first, every field as stored."""
    _search_corpus(env)
    env.models.preferred = ("“hard”",)
    stored = _stored(env)

    payload = env.search_json("crane")

    assert set(payload) == JSON_KEYS
    assert (payload["query"], payload["strategy"]) == ("crane", FIXED)
    results = payload["results"]
    assert [r["rank"] for r in results] == list(range(1, 11)), "10 results by default, numbered from 1"
    assert len(set(result_ids(payload))) == 10
    assert results[0]["text"] == TRICKY, "best first"
    for r in results:
        assert {k: r[k] for k in stored[r["chunk_id"]]} == stored[r["chunk_id"]]
        assert r["strategy"] == FIXED and r["section"] is None
        assert r["found_by"] and set(r["found_by"]) <= {"lexical", "semantic"}
        assert ("lexical" in r["found_by"]) == ("crane" in r["text"].lower()), r
    limited = env.search_json("crane", "--limit", "3")
    assert result_ids(limited) == result_ids(payload)[:3]


def test_ac_003_04_named_strategy_is_the_only_one_searched(env: RetrievalEnv) -> None:
    """AC-003-04: every result comes from the strategy the engineer names, with its section label."""
    _search_corpus(env)
    stored = {i: row for i, row in _stored(env).items() if row["strategy"] == STRUCTURE}

    payload = env.search_json("crane", "--strategy", STRUCTURE)

    assert payload["strategy"] == STRUCTURE
    assert set(result_ids(payload)) == set(stored)
    for r in payload["results"]:
        assert {k: r[k] for k in stored[r["chunk_id"]]} == stored[r["chunk_id"]]


@pytest.mark.parametrize("strategy", [FIXED, STRUCTURE])
def test_ac_003_04_text_output_shows_the_same_results(env: RetrievalEnv, strategy: str) -> None:
    """AC-003-04: the text output has the results of the JSON output, in the same order and with every field."""
    _search_corpus(env)
    results = env.search_json("crane", "--strategy", strategy)["results"]
    assert results

    run = env.search("crane", "--strategy", strategy)

    assert_exit(run, EXIT_OK)
    for i, (r, block) in enumerate(zip(results, _blocks(run, results), strict=True)):
        for value in (r["rank"], r["page_start"], r["page_end"], r["chunk_id"]):
            assert re.search(rf"\b{value}\b", block), f"{value} is missing in:\n{block}"
        assert r["source_url"] in block and r["strategy"] in block, block
        assert r["doc_type"].replace("_", " ") in block.lower().replace("_", " "), block
        assert r["section"] is None or r["section"] in block, block
        for search in ("lexical", "semantic"):
            if search in r["found_by"]:
                assert search in block.lower(), block
            elif i > 0:  # the first block also holds the notices
                assert search not in block.lower(), block


def test_ac_003_04_json_output_has_the_duration_of_each_stage(env: RetrievalEnv) -> None:
    """AC-003-04: query embedding, lexical search, semantic search, fusion, reranking and total."""
    _search_corpus(env)

    durations = env.search_json("crane")["durations_ms"]

    for stage in STAGES:
        assert isinstance(durations[stage], int | float) and durations[stage] >= 0, f"{stage}: {durations}"
    assert durations["total"] > 0


# -- AC-003-07 --------------------------------------------------------------------------------------------------
def test_ac_003_07_section_label_is_searchable_and_not_part_of_the_text(env: RetrievalEnv) -> None:
    """AC-003-07: a term only in the label is found by lexical search and was embedded; the text stays without it."""
    label = "19. LIST THE CONTRIBUTING CAUSE(S) OF ACCIDENT"
    text = "Poor housekeeping on the pipe rack."
    [labelled, _, acronyms] = env.add_document(
        "a", [Seed(text, label), Seed("The deck was wet.", "17. FINDINGS"), Seed("OCS: shelf.", "acronyms")],
        chunker=STRUCTURE,
    )  # fmt: skip

    assert_exit(env.embed(), EXIT_OK)
    [received] = [p for p in env.models.passages if text in p]
    assert label in received, "the label is part of the text given to the embedding model"

    payload = env.search_json("contributing", "--strategy", STRUCTURE)

    by_id = {r["chunk_id"]: r for r in payload["results"]}
    assert "lexical" in by_id[labelled]["found_by"]
    assert by_id[labelled]["text"] == text and by_id[labelled]["section"] == label
    assert all("lexical" not in r["found_by"] for i, r in by_id.items() if i != labelled)
    assert env.db.scalar("SELECT text FROM chunks WHERE id = %s", (labelled,)) == text
    titled = env.search_json("acronyms", "--strategy", STRUCTURE)
    assert "lexical" in found_by(titled)[acronyms], "`acronyms` is the title of a section, not a marker"


def test_ac_003_07_marker_labels_are_not_searchable(env: RetrievalEnv) -> None:
    """AC-003-07: `preamble`, `alert` and `structure_not_recognized` are neither searchable nor embedded."""
    texts = {"preamble": "Deck report.", "alert": "Hose burst.", "structure_not_recognized": "Pump stopped."}
    env.add_document("a", [Seed(text, label) for label, text in texts.items()], chunker=STRUCTURE)

    assert_exit(env.embed(), EXIT_OK)

    assert sorted(env.models.passages) == sorted(texts.values())
    for query in ("preamble", "alert", "structure", "recognized", "structure_not_recognized"):
        payload = env.search_json(query, "--strategy", STRUCTURE)
        assert set(map(frozenset, found_by(payload).values())) == {frozenset({"semantic"})}, query
    assert "lexical" in {s for by in found_by(env.search_json("hose", "--strategy", STRUCTURE)).values() for s in by}


# -- AC-003-08 --------------------------------------------------------------------------------------------------
def test_ac_003_08_uncovered_topic_gives_only_nearest_passages(env: RetrievalEnv) -> None:
    """AC-003-08: no shared word → exit 0, the output says so, results are semantic only and nothing is answered."""
    _search_corpus(env)
    query = "volcano eruption"

    payload = env.search_json(query)
    run = env.search(query)

    assert payload["results"]
    assert all(r["found_by"] == ["semantic"] for r in payload["results"])
    assert set(payload) == JSON_KEYS, "no answer, summary or claim of support"
    message = notice(payload, "no_lexical_match").lower()
    assert re.search(r"word|term", message) and re.search(r"meaning|semantic", message), message
    assert_exit(run, EXIT_OK)
    _blocks(run, payload["results"])  # nothing follows the results
    for code in ("no_lexical_match", "passages_not_answer"):
        assert_notice_in_text(run, payload, code)


def test_ac_003_08_every_search_says_results_are_not_an_answer(env: RetrievalEnv) -> None:
    """AC-003-08: with lexical matches too, the output says that results are passages to read, not an answer."""
    _search_corpus(env)

    payload = env.search_json("crane")
    run = env.search("crane")

    assert "no_lexical_match" not in notice_codes(payload)
    message = notice(payload, "passages_not_answer").lower()
    assert "passage" in message and "answer" in message, message
    assert_exit(run, EXIT_OK)
    assert_notice_in_text(run, payload, "passages_not_answer")
