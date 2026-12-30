"""AC-003-05, AC-003-08: words that a report joins with a slash or a period are found by lexical search.

Postgres reads "galley/diner" as a file path and "fell.The" as a host name, so without help it indexes each as one
word, and `search` would say that no chunk contains a word that its own results show.
"""

from __future__ import annotations

import pytest

from tests.support.ingest import EXIT_OK, assert_exit
from tests.support.retrieval import RetrievalEnv, found_by, notice_codes

pytestmark = pytest.mark.integration

CORPUS = {
    "SLASH": "The fire started in the galley/diner area.",
    "SLASHES": "Type of accident: SLIP/TRIP/FALL",
    "PERIOD": "A worker fell.The deck was wet.",
    "APART": "He made a trip to the platform.",
    "OTHER": "Statements were taken from personnel aboard.",
}


@pytest.mark.parametrize(
    ("query", "expected"),
    [
        ("galley", {"SLASH"}),
        ("diner", {"SLASH"}),
        ("slip", {"SLASHES"}),
        ("fall", {"SLASHES"}),
        ("fell", {"PERIOD"}),
        ("deck", {"PERIOD"}),
        ("galley/diner", {"SLASH"}),
        ("diner/galley", {"SLASH"}),
        ("trip/fall", {"SLASHES", "APART"}),
        ("slipped.fell", {"SLASHES", "PERIOD"}),
    ],
)
def test_ac_003_05_ac_003_08_joined_words_are_found_by_lexical_search(
    env: RetrievalEnv, query: str, expected: set[str]
) -> None:
    """AC-003-05, AC-003-08: each joined word finds its chunk, also when the query is joined, and the output does not
    say that no chunk contains the words. What is embedded and shown is the stored text."""
    ids = dict(zip(CORPUS, env.add_document("a", list(CORPUS.values())), strict=True))
    assert_exit(env.embed(), EXIT_OK)
    assert sorted(env.models.passages) == sorted(CORPUS.values())

    payload = env.search_json(query)

    lexical = {i for i, by in found_by(payload).items() if "lexical" in by}
    assert lexical == {ids[name] for name in expected}
    assert "no_lexical_match" not in notice_codes(payload)
    assert {r["chunk_id"]: r["text"] for r in payload["results"]} == {ids[n]: text for n, text in CORPUS.items()}


ABBREVIATIONS_AND_LISTS = {
    "ABBREVIATION": "The A/C unit was replaced.",
    "LOOSE_LETTER": "See item c of the permit.",
    "LIST_ITEM": "3.Rosebud platform",
    "SPACE_BEFORE": "OPERATOR'S REPRESENTATIVE /SUPERVISOR",
}


@pytest.mark.parametrize(
    ("query", "expected"),
    [
        ("A/C", {"ABBREVIATION"}),
        ("a/c unit", {"ABBREVIATION"}),
        ("rosebud", {"LIST_ITEM"}),
        ("supervisor", {"SPACE_BEFORE"}),
        ("representative", {"SPACE_BEFORE"}),
    ],
)
def test_ac_003_05_ac_003_08_abbreviations_stay_whole_and_list_items_are_found(
    env: RetrievalEnv, query: str, expected: set[str]
) -> None:
    """AC-003-05, AC-003-08: an abbreviation does not match a loose letter, and a word joined to the number of its list
    item or to a slash after a space is found, so the output does not say that no chunk contains it."""
    ids = dict(zip(ABBREVIATIONS_AND_LISTS, env.add_document("a", list(ABBREVIATIONS_AND_LISTS.values())), strict=True))
    assert_exit(env.embed(), EXIT_OK)

    payload = env.search_json(query)

    lexical = {i for i, by in found_by(payload).items() if "lexical" in by}
    assert lexical == {ids[name] for name in expected}
    assert "no_lexical_match" not in notice_codes(payload)
