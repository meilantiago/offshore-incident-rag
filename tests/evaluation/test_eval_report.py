"""AC-004-10, AC-004-11: what the report says it measured, and the quality threshold."""

from __future__ import annotations

import json
import re
import subprocess
from importlib.metadata import version
from pathlib import Path
from typing import Any

import pytest

from tests.support.evaluation import (
    STRATEGIES,
    EvalEnv,
    Item,
    about_two_searches,
    add_ladder,
    add_two_searches,
    assert_no_question,
    assert_shows,
    close,
    make_item,
    manifest_entry,
    metric,
    quote,
    step,
    toml_text,
    without_times,
)
from tests.support.ingest import EXIT_OK, EXIT_PARTIAL
from tests.support.models import EMBED_MODEL, EMBED_REVISION, RERANK_MODEL, RERANK_REVISION
from tests.support.retrieval import assert_notice_in_text, doc_url, notice, notice_codes
from tests.support.structure import FIXED, STRUCTURE

pytestmark = pytest.mark.integration

REPOSITORY = Path(__file__).resolve().parents[2]
SHA256 = re.compile(r"[0-9a-f]{64}")
ITEMS = [make_item("first", step(1)), make_item("eleventh", step(11))]


# -- AC-004-10 --------------------------------------------------------------------------------------------------
def test_ac_004_10_two_runs_give_the_same_figures(ev: EvalEnv) -> None:
    """AC-004-10: same golden set, corpus and settings → everything is the same except the date and the durations."""
    add_two_searches(ev)
    ev.ready(*(about_two_searches(f"q-{n}", n) for n in ("lex01", "lex05", "sem02", "sem08", "far01", "out01")))

    _, first = ev.evaluate()
    _, second = ev.evaluate()

    assert without_times(second) == without_times(first)
    assert first["generated_at"] and second["generated_at"]
    value = metric(first, FIXED, "recall_at_10")
    assert value["low"] < value["high"], "the intervals compared come from resampling"


def test_ac_004_10_report_identifies_what_it_measured(ev: EvalEnv) -> None:
    """AC-004-10: golden set, corpus, strategies, embeddings, reranking, search settings, code and statistics."""
    add_ladder(ev)
    ev.ready(*ITEMS)

    _, report = ev.evaluate()

    measured = report["measured"]
    golden = measured["golden_set"]
    assert SHA256.fullmatch(golden["sha256"])
    assert (golden["items"], golden["evaluated"], golden["unsupported"]) == (2, 2, 0)
    assert measured["corpus"]["documents"] == 3
    assert SHA256.fullmatch(measured["corpus"]["fingerprint"])
    assert measured["corpus"]["manifest_not_stored"] == [] and measured["corpus"]["stored_not_in_manifest"] == []
    assert measured["strategies"] == {
        FIXED: [{"size": 250, "overlap": 40}],
        STRUCTURE: [{"size_cap": 250, "version": 1}],
    }
    text_form = ev.db.scalar("SELECT text_form FROM embedding_configs")
    assert measured["embedding"] == {"model": EMBED_MODEL, "revision": EMBED_REVISION, "text_form": text_form}
    assert measured["reranker"] == {"model": RERANK_MODEL, "revision": RERANK_REVISION}
    assert measured["search"] == {"rerank": True, "candidates": 50, "rrf_constant": 60}
    statistics = measured["statistics"]
    assert isinstance(statistics["seed"], int)
    assert {k: v for k, v in statistics.items() if k != "seed"} == {
        "resamples": 10000, "confidence": 0.95, "equal_text_words": 2500,
    }  # fmt: skip


def test_ac_004_10_report_names_the_version_of_the_code(ev: EvalEnv) -> None:
    """AC-004-10: the package version and the commit of the code that ran, not of the working directory, which here is
    not a git repository."""
    add_ladder(ev)
    ev.ready(*ITEMS)

    _, report = ev.evaluate()

    head = subprocess.run(
        ["git", "rev-parse", "HEAD"], cwd=REPOSITORY, capture_output=True, text=True, check=True
    ).stdout.strip()
    code = report["measured"]["code"]
    assert code["version"] == version("offshore-incident-rag")
    assert code["commit"] == head
    assert isinstance(code["modified"], bool)


def test_ac_004_10_report_has_its_durations(ev: EvalEnv) -> None:
    """AC-004-10: the duration, and the time of each search stage of both strategies."""
    add_ladder(ev)
    ev.ready(*ITEMS)

    _, report = ev.evaluate()

    for strategy in STRATEGIES:
        durations = report["strategies"][strategy]["durations_ms"]
        for stage in ("query_embedding", "lexical", "semantic", "fusion", "reranking"):
            assert durations[stage] >= 0, f"{strategy}: {durations}"
    # The plan does not name the field of the total: a field of the report, or `total` in each strategy.
    whole_run = [k for k in report if "duration" in k]
    assert whole_run or all(report["strategies"][s]["durations_ms"].get("total", 0) > 0 for s in STRATEGIES)


def test_ac_004_10_hash_and_fingerprint_change_with_what_they_identify(ev: EvalEnv) -> None:
    """AC-004-10: a changed question changes the hash of the golden set, but a comment does not; a document stored with
    another hash changes the fingerprint of the corpus."""

    def identity() -> tuple[str, str]:
        measured = ev.evaluate()[1]["measured"]
        return measured["golden_set"]["sha256"], measured["corpus"]["fingerprint"]

    add_ladder(ev)
    ev.add_report("unrelated", ["A page that no question is about."])
    ev.ready(*ITEMS)
    golden, corpus = identity()

    file = ev.golden_dir / "first.toml"
    file.write_bytes(b"# page 6 of the PDF\r\n" + file.read_bytes().replace(b"\n", b"\r\n"))
    assert identity() == (golden, corpus), "comments and line endings are not content"

    ev.write_golden(make_item("first", step(1), question="Invented question, asked in another way?"), ITEMS[1])
    changed_golden, same_corpus = identity()
    assert changed_golden != golden and same_corpus == corpus

    ev.write_golden(*ITEMS)
    ev.db.conn.execute("UPDATE documents SET sha256 = %s WHERE source_url = %s", ("f6" * 32, doc_url("unrelated")))
    same_golden, changed_corpus = identity()
    assert same_golden == golden and changed_corpus != corpus


def test_ac_004_10_differences_between_manifest_and_corpus_are_listed(ev: EvalEnv) -> None:
    """AC-004-10: the documents of the manifest that are not stored, those stored with another hash included, and the
    stored ones that are not in the manifest. They do not change the exit code."""
    add_ladder(ev)
    ev.add_report("replaced", ["A made-up page."])
    ev.add_report("extra", ["Another made-up page."])
    ev.ready(*ITEMS)
    ladder = [manifest_entry(url) for url in {step(1)["source_url"], step(8)["source_url"]}]
    pinned = manifest_entry(step(11)["source_url"], sha=step(11)["sha256"])
    ev.write_manifest(
        [*ladder, pinned, manifest_entry(doc_url("replaced"), sha="a7" * 32), manifest_entry(doc_url("not-stored"))]
    )

    _, report = ev.evaluate(EXIT_OK)

    corpus = report["measured"]["corpus"]
    assert corpus["documents"] == 5
    assert sorted(_urls(corpus["manifest_not_stored"])) == [doc_url("not-stored"), doc_url("replaced")]
    not_listed = _urls(corpus["stored_not_in_manifest"])
    assert doc_url("extra") in not_listed
    assert not {step(1)["source_url"], step(8)["source_url"], step(11)["source_url"]} & set(not_listed)


def _urls(entries: list[Any]) -> list[str]:
    """The plan fixes the lists and not whether each entry is a URL or an object with one."""
    return [e if isinstance(e, str) else e["source_url"] for e in entries]


@pytest.mark.parametrize("log_format", ["console", "json"])
def test_ac_004_10_questions_are_not_repeated(ev: EvalEnv, log_format: str) -> None:
    """AC-004-10: the report names the items by id, and neither it nor the output nor the logs have a question."""
    ev.setenv("LOG_FORMAT", log_format)
    add_ladder(ev)
    ev.ready(*ITEMS, make_item("no-support", unsupported=True))
    assert "Invented question" in toml_text(ITEMS[0]), "what is looked for is in the golden set"

    run, report = ev.evaluate()

    assert "evaluation.completed" in run.output, f"the event was not logged\n{run.describe()}"
    assert_no_question(run.output)
    assert_no_question(json.dumps(report, ensure_ascii=False))
    for strategy in STRATEGIES:
        assert {q["id"] for q in report["strategies"][strategy]["questions"]} == {"first", "eleventh"}


# -- AC-004-11 --------------------------------------------------------------------------------------------------
# recall@10 of fixed_words is 1/2 with ITEMS: "first" is found at 1 and "eleventh" at 11.
@pytest.mark.parametrize(
    ("value", "reached"),
    [
        pytest.param(0.4, True, id="above it"),
        pytest.param(0.5, True, id="equal to it"),
        pytest.param(0.6, False, id="below it"),
    ],
)
def test_ac_004_11_threshold_is_compared_with_the_measured_value(ev: EvalEnv, value: float, reached: bool) -> None:
    """AC-004-11: the report shows the threshold, the measured value with its interval and whether it is reached. The
    exit code is 0 in every case."""
    add_ladder(ev)
    ev.ready(*ITEMS, recall_at_10=value)

    run, report = ev.evaluate(EXIT_OK)

    threshold = report["threshold"]
    assert (threshold["strategy"], threshold["metric"], threshold["value"]) == (FIXED, "recall_at_10", value)
    measured = metric(report, FIXED, "recall_at_10")
    assert measured["mean"] == close(0.5)
    assert {k: threshold["measured"][k] for k in ("mean", "low", "high")} == {
        k: measured[k] for k in ("mean", "low", "high")
    }
    assert threshold["reached"] is reached
    assert not {"no_threshold", "threshold_not_applicable"} & notice_codes(report)
    lines = [line for line in run.stdout.splitlines() if "threshold" in line.lower()]
    assert lines, run.describe()
    assert_shows("\n".join(lines), value)


def test_ac_004_11_no_threshold_set(ev: EvalEnv) -> None:
    """AC-004-11: with none set, the report says so and does not say that it is reached or not."""
    add_ladder(ev)
    ev.ready(*ITEMS)

    run, report = ev.evaluate(EXIT_OK)

    assert (report["threshold"]["value"], report["threshold"]["reached"]) == (None, None)
    assert "threshold" in notice(report, "no_threshold").lower()
    assert_notice_in_text(run, report, "no_threshold")


@pytest.mark.parametrize("value", [None, 0.1], ids=["none set", "set"])
def test_ac_004_11_incomplete_report_cannot_set_or_check_a_threshold(ev: EvalEnv, value: float | None) -> None:
    """AC-004-11: a report without some golden items says that it cannot be used for a threshold, and does not say
    whether one is reached, even with a value well above it."""
    add_ladder(ev)
    gone: Item = make_item("gone", quote("never-stored", 1, "any words"))
    ev.ready(*ITEMS, gone, recall_at_10=value)

    run, report = ev.evaluate(EXIT_PARTIAL)

    assert report["complete"] is False
    assert report["threshold"]["reached"] is None
    assert "threshold" in notice(report, "threshold_not_applicable").lower()
    assert_notice_in_text(run, report, "threshold_not_applicable")
