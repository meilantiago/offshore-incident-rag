"""AC-004-01, and the check in AC-004-02 and AC-004-03: `offshore-rag eval check` on candidates and golden items."""

from __future__ import annotations

import re
from collections.abc import Callable
from typing import Any

import pytest

from tests.support.evaluation import (
    MALFORMED,
    EvalEnv,
    Files,
    assert_lists_mismatch,
    assert_names,
    assert_stopped_before_database_and_models,
    made_up_passage,
    make_item,
    numbers_about,
    quote,
    two_golden_files,
    unsupported,
)
from tests.support.ingest import EXIT_FATAL, EXIT_OK, EXIT_PARTIAL, assert_exit, sha256
from tests.support.models import EMBEDDING, RERANKING
from tests.support.retrieval import assert_names_connection, doc_url, limited_connection, migrate_to_0002
from tests.support.structure import ALERT, COMMITTED, DISTRICT, PANEL, parsed_pages, serve_docs

# One made-up district report. Page 1 has 45 words, with line breaks and runs of spaces as extracted text has.
BARGE_PAGE_1 = (
    "The barge arrived at dawn and the crew\nmoved four pallets  of drill pipe to the\n\n"
    "lower deck before the wind changed. At noon\nthe foreman paused the work because a lifting\n"
    "eye was bent, and nobody touched the remaining\npallets until a new eye was\nwelded and tested."
)
BARGE_PAGE_2 = "The barge left at dusk with every pallet lashed."
PANEL_PAGE = "The panel found that the pump had no spare filter."
ALERT_PAGE = "Check every filter before the pump is started again."


def _corpus(ev: EvalEnv) -> None:
    """Three documents, without chunks: the check does not need any."""
    ev.add_report("barge", [BARGE_PAGE_1, BARGE_PAGE_2])
    ev.add_report("pump", [PANEL_PAGE], doc_type="panel_report")
    ev.add_report("filter", [ALERT_PAGE], doc_type="safety_alert")


def _matching_items() -> list[dict[str, Any]]:
    """3 district, 2 panel and 1 alert question with 8 passages, and 4 questions without support."""
    first_40_words = " ".join(BARGE_PAGE_1.split()[:40])
    return [
        make_item(
            "district-1",
            quote("barge", 1, "the foreman paused the work"),
            quote("barge", 1, "a lifting eye was bent,"),
            quote("barge", 2, "left at dusk"),
        ),
        make_item("district-2", quote("barge", 1, first_40_words)),
        make_item("district-3", quote("barge", 1, "  moved four\npallets of   drill pipe to\tthe lower\n\ndeck ")),
        make_item("panel-1", quote("pump", 1, "the pump had no spare filter."), reference_answer="It had none."),
        make_item("panel-2", quote("pump", 1, PANEL_PAGE)),
        make_item("alert-1", quote("filter", 1, "Check every filter")),
        *(unsupported(f"no-support-{i}") for i in range(1, 5)),
    ]


# -- AC-004-01 --------------------------------------------------------------------------------------------------
@pytest.mark.integration
@pytest.mark.parametrize("where", ["golden set by default", "directory of candidates"])
def test_ac_004_01_items_that_match_are_counted(ev: EvalEnv, where: str) -> None:
    """AC-004-01: every passage is on its page, white space aside → exit 0 with the number of items per document type,
    of passages and of questions without support. No model, no search and no file written."""
    _corpus(ev)
    ev.models.fails_to_load = {EMBEDDING, RERANKING}
    if where == "golden set by default":
        ev.write_golden(*_matching_items())
        args: tuple[str, ...] = ()
    else:
        ev.write_candidates(*_matching_items())  # candidates do not say who reviewed them
        args = ("eval/candidates",)
    before = ev.files()

    run = ev.check(*args)

    assert_exit(run, EXIT_OK)
    assert 3 in numbers_about(run.stdout, "district"), run.describe()
    assert 2 in numbers_about(run.stdout, "panel"), run.describe()
    assert 1 in numbers_about(run.stdout, "alert"), run.describe()
    assert 8 in numbers_about(run.stdout, "passages"), run.describe()
    assert 4 in numbers_about(run.stdout, r"unsupported|without support|not support"), run.describe()
    assert ev.models.loaded == [] and ev.models.queries == []
    assert ev.files() == before


@pytest.mark.integration
def test_ac_004_01_a_single_file_can_be_checked(ev: EvalEnv) -> None:
    """AC-004-01: given one candidate file, only that item is checked."""
    _corpus(ev)
    good, bad = _matching_items()[0], make_item("broken", quote("barge", 1, "words that are not there"))
    ev.write_candidates(good, bad)

    run = ev.check("eval/candidates/district-1.toml")

    assert_exit(run, EXIT_OK)
    assert 3 in numbers_about(run.stdout, "passages"), run.describe()
    assert "broken" not in run.output
    assert_exit(ev.check("eval/candidates/broken.toml"), EXIT_PARTIAL)


@pytest.mark.integration
def test_ac_004_01_quotes_of_real_reports_match_the_ingested_pages(pipeline_eval: EvalEnv) -> None:
    """AC-004-01: quotes typed by hand from the committed BSEE fixtures match the pages stored by `ingest`, although
    the PDF breaks their lines elsewhere."""
    by_url = serve_docs(pipeline_eval.bsee, COMMITTED)
    assert_exit(pipeline_eval.bsee.ingest(), EXIT_OK)
    url = {doc.name: u for u, doc in by_url.items()}
    texts = {
        DISTRICT: (2, "an information technology specialist stepped into an open floor panel while working in"),
        PANEL: (6, "(1) improper monitoring of the Hercules Offshore equipment inspection program, (2) lift crew"),
        ALERT: (2, "The battery had not been used or serviced for about two years and was stored in a small"),
    }
    for doc, (page, text) in texts.items():  # the case is about line breaks
        stored = {number: content for number, content, _ in parsed_pages(doc.data())}[page]
        assert text not in stored and text in " ".join(stored.split())
    pipeline_eval.write_candidates(
        *(
            make_item(
                f"real-{doc.doc_type}",
                {"source_url": url[doc.name], "sha256": sha256(doc.data()), "page": page, "text": text},
            )
            for doc, (page, text) in texts.items()
        )
    )

    run = pipeline_eval.check("eval/candidates")

    assert_exit(run, EXIT_OK)
    assert 3 in numbers_about(run.stdout, "passages"), run.describe()


# -- AC-004-02 --------------------------------------------------------------------------------------------------
@pytest.mark.parametrize(("change", "named"), MALFORMED)
def test_ac_004_02_check_names_a_malformed_item(
    offline_eval: EvalEnv, change: Callable[[Files], None], named: tuple[str, ...]
) -> None:
    """AC-004-02: a malformed golden item → fatal before the database and the models, named with its problem."""
    files = two_golden_files()
    change(files)
    offline_eval.write_files(offline_eval.golden_dir, files)
    connection = offline_eval.unreachable_database()

    run = offline_eval.check()

    assert_exit(run, EXIT_FATAL)
    assert_names(run, named)
    assert_stopped_before_database_and_models(offline_eval, run, connection)
    assert offline_eval.report_files() == {}


def test_ac_004_02_check_names_every_problem(offline_eval: EvalEnv) -> None:
    """AC-004-02: with several problems, in several items and twice in one, all are named with their item id."""
    offline_eval.write_candidates(
        make_item("good-1", made_up_passage(1)),
        make_item("bad-1"),  # neither passages nor the mark
        make_item("bad-2", {**made_up_passage(2), "text": ""}, {**made_up_passage(3), "source_url": ""}),
        make_item("bad-3", made_up_passage(4), question=" "),
    )
    connection = offline_eval.unreachable_database()

    run = offline_eval.check("eval/candidates")

    assert_exit(run, EXIT_FATAL)
    assert_names(run, ("bad-1", "bad-2", "bad-3", "source_url", "text", "question"))
    assert "good-1" not in run.output, run.describe()
    assert_stopped_before_database_and_models(offline_eval, run, connection)


@pytest.mark.parametrize("state", ["missing", "empty"])
@pytest.mark.parametrize("args", [(), ("eval/candidates",)], ids=["golden", "candidates"])
def test_ac_004_02_nothing_to_check_is_fatal(offline_eval: EvalEnv, args: tuple[str, ...], state: str) -> None:
    """AC-004-02: a golden set, or a directory of candidates, that is missing or has no item → fatal, path named."""
    directory = offline_eval.candidates_dir if args else offline_eval.golden_dir
    if state == "empty":
        offline_eval.write_files(directory, {})
    connection = offline_eval.unreachable_database()

    run = offline_eval.check(*args)

    assert_exit(run, EXIT_FATAL)
    assert_names(run, (rf"eval[/\\]{directory.name}",))
    assert_stopped_before_database_and_models(offline_eval, run, connection)


# -- AC-004-03 --------------------------------------------------------------------------------------------------
@pytest.mark.integration
@pytest.mark.parametrize(
    ("passage", "cause"),
    [
        pytest.param(quote("never-stored", 1, "The barge left"), "document_not_stored", id="document not stored"),
        pytest.param(quote("barge", 2, "The barge left", sha="e5" * 32), "hash_mismatch", id="another hash"),
        pytest.param(quote("barge", 2, "The barge left at noon"), "passage_not_on_page", id="a word changed"),
        pytest.param(quote("barge", 2, "the barge left"), "passage_not_on_page", id="another case"),
        pytest.param(quote("barge", 2, "arge left at dusk"), "passage_not_on_page", id="part of a word"),
        pytest.param(quote("barge", 2, "The barge at dusk"), "passage_not_on_page", id="a word left out"),
        pytest.param(quote("barge", 1, "The barge left"), "passage_not_on_page", id="on another page"),
        pytest.param(quote("barge", 3, "The barge left"), "passage_not_on_page", id="page that does not exist"),
    ],
)
def test_ac_004_03_check_lists_the_items_that_do_not_match(ev: EvalEnv, passage: dict[str, Any], cause: str) -> None:
    """AC-004-03: an item whose passage is not in the corpus as quoted is listed with its URL and its cause, exit 3."""
    _corpus(ev)
    fine = quote("barge", 2, "at dusk with every pallet")
    ev.write_golden(make_item("item-good", fine), make_item("item-bad", fine, passage))

    run = ev.check()

    assert_exit(run, EXIT_PARTIAL)
    assert_lists_mismatch(run, "item-bad", passage["source_url"], cause)
    assert "item-good" not in run.output, run.describe()
    assert ev.report_files() == {}


# -- plan.md#CLI and exit codes: the check needs a corpus (the evaluation is in test_eval_errors.py) -------------------
@pytest.mark.integration
def test_ac_004_03_check_on_an_empty_corpus_is_fatal(ev: EvalEnv) -> None:
    """AC-004-03: with nothing ingested the items are not listed one by one; the error says to run `ingest`."""
    ev.write_golden(make_item("item-1", made_up_passage()))

    run = ev.check()

    assert_exit(run, EXIT_FATAL)
    assert_names(run, (r"empty|no documents", r"\bingest\b"))


def test_ac_004_03_check_with_unreachable_database_is_fatal(offline_eval: EvalEnv) -> None:
    """AC-004-03: a well-formed set cannot be matched without the database → fatal, named without the password."""
    offline_eval.write_golden(make_item("item-1", made_up_passage()))
    connection = offline_eval.unreachable_database()

    run = offline_eval.check()

    assert_exit(run, EXIT_FATAL)
    assert_names_connection(run, connection)


@pytest.mark.integration
@pytest.mark.parametrize("schema", ["missing", "before_0003"])
def test_ac_004_03_check_with_unmigrated_schema_is_fatal(
    unmigrated_eval: EvalEnv, limited_role: tuple[str, str], schema: str
) -> None:
    """AC-004-03: a schema that is missing or not fully migrated → fatal."""
    role, password = limited_role
    if schema == "before_0003":
        migrate_to_0002(unmigrated_eval.db, role, unmigrated_eval.monkeypatch)
    connection = limited_connection(unmigrated_eval.db, role, password)
    unmigrated_eval.setenv("DATABASE_URL", connection.url)
    unmigrated_eval.write_golden(make_item("item-1", quote("barge", 2, "at dusk")))

    run = unmigrated_eval.check()

    assert_exit(run, EXIT_FATAL)
    assert_names_connection(run, connection)
    assert re.search(r"schema|migrat", run.output, re.IGNORECASE), run.describe()
    assert doc_url("barge") not in run.output
