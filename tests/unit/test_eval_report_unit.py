"""The report of `eval retrieval`: JSON, notices, threshold, summary and code version (spec 004 T11)."""

from __future__ import annotations

import json
import re
import subprocess
from collections.abc import Mapping, Sequence
from dataclasses import replace
from datetime import UTC, datetime
from fractions import Fraction
from pathlib import Path
from typing import Any

import pytest

from offshore_rag import __version__
from offshore_rag.evaluation.golden import GoldenItem, GoldenSet, Passage
from offshore_rag.evaluation.matching import Mismatch
from offshore_rag.evaluation.metrics import Miss, QuestionScores
from offshore_rag.evaluation.report import (
    CodeVersion,
    EvaluationReport,
    code_version,
    format_evaluation_summary,
    write_evaluation_report,
)
from offshore_rag.evaluation.run import (
    STRATEGIES,
    Comparison,
    CorpusIdentity,
    EvaluationInputs,
    RetrievalEvaluation,
    SearchSettings,
    StrategyResult,
)
from offshore_rag.evaluation.stats import Estimate
from offshore_rag.evaluation.thresholds import Thresholds
from offshore_rag.retrieval.models import RerankModelSpec
from offshore_rag.retrieval.store import EmbeddingConfig
from tests.support.evaluation import assert_never_says_equal, assert_shows
from tests.support.structure import FIXED, STRUCTURE

F = Fraction
WIDE = Estimate(F(1, 2), F(1, 4), F(3, 4), 4)
FLAT = Estimate(F(1), F(1), F(1), 4)
METRICS = ("recall_at_5", "recall_at_10", "mrr_at_10", "recall_at_equal_text")
STAGES = ("lexical", "semantic", "fused", "reranked")
AT = datetime(2027, 1, 10, 12, 30, tzinfo=UTC)
CODE = CodeVersion("1.2.3", "c" * 40, False)
GONE = Mismatch("gone", 2, "https://x.test/gone.pdf", "document_not_stored")

SCORES = QuestionScores(
    item_id="item-1",
    doc_type="panel_report",
    found_ranks=(3, None),
    metrics=dict.fromkeys(METRICS, F(1, 2)),
    recall_at_10_by_stage=dict.fromkeys(STAGES, F(1, 2)),
    missed=(Miss(2, "ranked_lower", True),),
    first_results=(12, 11),
    words_first_10=30,
    short_first_10=1,
    ran_out_of_results=True,
)
RESULT = StrategyResult(
    metrics=dict.fromkeys(METRICS, WIDE),
    recall_at_10_by_doc_type={"panel_report": WIDE},
    recall_at_10_by_stage=dict.fromkeys(STAGES, WIDE),
    short_result_share=F(1, 4),
    median_words_first_10=1234.5,
    ran_out_of_results=1,
    questions=(SCORES,),
    durations_ms={"lexical": 12.345},
)
NOT_SHOWN = Comparison(Estimate(F(1, 4), F(-1, 4), F(1, 2), 4), F(1, 2), False, 1, 2)
SHOWN = replace(NOT_SHOWN, p_value=F(1, 128), significant=True)


def _golden(*, unsupported: int = 0) -> GoldenSet:
    quote = Passage(source_url="https://x.test/a.pdf", sha256="a" * 64, page=1, text="w01")
    items = [GoldenItem(id="item-1", question="Invented question one?", passages=(quote,))]
    items += [
        GoldenItem(id=f"no-{i}", question=f"Invented question {i}?", unsupported=True) for i in range(unsupported)
    ]
    return GoldenSet(tuple(items), "d" * 64)


def _report(
    *,
    threshold: float | None = None,
    unsupported: int = 0,
    primary: Comparison = SHOWN,
    strategies: Mapping[str, StrategyResult] | None = None,
    left_out: Sequence[Mismatch] = (),
    rerank: bool = True,
) -> EvaluationReport:
    evaluation = RetrievalEvaluation(
        inputs=EvaluationInputs(_golden(unsupported=unsupported), Thresholds(0.05, threshold), []),
        corpus=CorpusIdentity(3, "e" * 64, ["https://x.test/n.pdf"], [], {s: [{"size": 1}] for s in STRATEGIES}),
        settings=SearchSettings(rerank=rerank, candidates=50),
        embedding=EmbeddingConfig("org/embed", "r1", "text/1", 8),
        reranker=RerankModelSpec("org/rerank", "r2") if rerank else None,
        left_out=tuple(left_out),
        evaluated=1,
        unsupported=unsupported,
        strategies={s: RESULT for s in STRATEGIES} | dict(strategies or {}),
        comparison={"recall_at_equal_text": primary, "recall_at_10": NOT_SHOWN},
        duration_ms=987.654,
    )
    return EvaluationReport(evaluation, CODE, AT)


def _codes(report: EvaluationReport) -> list[str]:
    return [n["code"] for n in report.to_json()["notices"]]


def _message(report: EvaluationReport, code: str) -> str:
    [message] = [n["message"] for n in report.to_json()["notices"] if n["code"] == code]
    assert message in format_evaluation_summary(report), "the summary has the same notices"
    return str(message)


# -- JSON ---------------------------------------------------------------------------------------------------------
def test_ac_004_10_the_json_has_the_shape_of_the_plan() -> None:
    wide = {"mean": 0.5, "low": 0.25, "high": 0.75, "questions": 4}
    strategy = {
        "metrics": dict.fromkeys(METRICS, wide),
        "recall_at_10_by_doc_type": {"panel_report": wide},
        "recall_at_10_by_stage": dict.fromkeys(STAGES, wide),
        "missed": [{"id": "item-1", "passage": 2, "cause": "ranked_lower", "embedded_in_part": True}],
        "short_result_share": 0.25,
        "median_words_first_10": 1234.5,
        "ran_out_of_results": 1,
        "questions": [{"id": "item-1", "found_ranks": [3, None], "first_results": [12, 11]}],
        "durations_ms": {"lexical": 12.3},
    }
    difference = {"mean": 0.25, "low": -0.25, "high": 0.5, "fixed_words_better": 1, "structure_aware_better": 2}

    data = _report(threshold=0.4, left_out=[GONE], unsupported=1).to_json()

    assert data.pop("notices")
    assert json.loads(json.dumps(data)) == {
        "generated_at": "2027-01-10T12:30:00+00:00",
        "duration_ms": 987.7,
        "complete": False,
        "measured": {
            "golden_set": {"sha256": "d" * 64, "items": 2, "evaluated": 1, "unsupported": 1},
            "corpus": {
                "documents": 3,
                "fingerprint": "e" * 64,
                "manifest_not_stored": ["https://x.test/n.pdf"],
                "stored_not_in_manifest": [],
            },
            "strategies": {FIXED: [{"size": 1}], STRUCTURE: [{"size": 1}]},
            "embedding": {"model": "org/embed", "revision": "r1", "text_form": "text/1"},
            "reranker": {"model": "org/rerank", "revision": "r2"},
            "search": {"rerank": True, "candidates": 50, "rrf_constant": 60},
            "code": {"version": "1.2.3", "commit": "c" * 40, "modified": False},
            "statistics": {"seed": 0, "resamples": 10000, "confidence": 0.95, "equal_text_words": 2500},
        },
        "left_out": [{"id": "gone", "source_url": GONE.source_url, "cause": "document_not_stored"}],
        "strategies": {FIXED: strategy, STRUCTURE: strategy},
        "comparison": {
            "difference": "structure_aware - fixed_words",
            "level": 0.05,
            "recall_at_equal_text": {"primary": True, **difference, "p_value": 1 / 128, "significant": True},
            "recall_at_10": {"primary": False, **difference, "p_value": 0.5, "significant": False},
        },
        "threshold": {"strategy": FIXED, "metric": "recall_at_10", "value": 0.4, "measured": wide, "reached": None},
    }


def test_ac_004_10_no_question_in_the_json_or_the_summary() -> None:
    report = _report(unsupported=2, left_out=[GONE])

    assert "Invented question" not in json.dumps(report.to_json())
    assert "Invented question" not in format_evaluation_summary(report)


def test_the_report_is_a_new_file_named_after_its_date(tmp_path: Path) -> None:
    first = write_evaluation_report(_report(), tmp_path)
    second = write_evaluation_report(_report(threshold=0.4), tmp_path)

    assert first.name == "retrieval-eval-20270110T123000.000000Z.json"
    assert second != first and second.parent == first.parent == tmp_path / "reports"
    assert json.loads(first.read_text(encoding="utf-8")) == _report().to_json()


# -- notices ------------------------------------------------------------------------------------------------------
@pytest.mark.parametrize(
    ("changes", "codes"),
    [
        pytest.param({}, set(), id="only the one that is always there"),
        pytest.param({"unsupported": 2}, {"unsupported_not_measured"}, id="unsupported"),
        pytest.param({"left_out": [GONE]}, {"incomplete", "threshold_not_applicable"}, id="incomplete"),
        pytest.param({"rerank": False}, {"rerank_off"}, id="rerank off"),
        pytest.param({"primary": NOT_SHOWN}, {"no_difference_shown"}, id="no difference shown"),
        pytest.param({"threshold": None}, {"no_threshold"}, id="no threshold"),
        pytest.param(
            {"threshold": None, "left_out": [GONE]},
            {"no_threshold", "incomplete", "threshold_not_applicable"},
            id="incomplete without a threshold",
        ),
        pytest.param(
            {"strategies": {FIXED: replace(RESULT, recall_at_10_by_doc_type={"panel_report": FLAT})}},
            set(),
            id="a flat interval of one document type",
        ),
        pytest.param(
            {"strategies": {FIXED: replace(RESULT, recall_at_10_by_stage={"lexical": FLAT, "fused": WIDE})}},
            {"zero_width_interval"},
            id="a flat interval of one stage",
        ),
    ],
)
def test_each_notice_under_its_condition(changes: dict[str, Any], codes: set[str]) -> None:
    """AC-004-03, AC-004-04, AC-004-06 to AC-004-08, AC-004-11."""
    found = _codes(_report(**{"threshold": 0.4, **changes}))

    assert found[0] == "multi_incident_not_measured"
    assert len(found) == len(set(found)) and set(found[1:]) == codes


def test_ac_004_04_the_zero_width_notice_names_the_figures() -> None:
    flat = replace(RESULT, metrics={**RESULT.metrics, "recall_at_5": FLAT}, recall_at_10_by_stage={"lexical": FLAT})

    message = _message(_report(strategies={STRUCTURE: flat}), "zero_width_interval")

    assert "not mean certainty" in message
    assert STRUCTURE in message and "recall_at_5" in message and "lexical" in message
    assert FIXED not in message and "mrr_at_10" not in message


def test_ac_004_08_the_unsupported_notice_has_their_number() -> None:
    assert re.search(r"\b2\b.*refus", _message(_report(unsupported=2), "unsupported_not_measured"))


# -- comparison ---------------------------------------------------------------------------------------------------
def test_ac_004_06_a_difference_that_is_not_shown_is_never_called_equality() -> None:
    report = _report(primary=NOT_SHOWN)

    message = _message(report, "no_difference_shown")

    assert "did not show a difference" in message
    assert_never_says_equal(message)
    assert_never_says_equal(format_evaluation_summary(report))


def test_ac_004_06_the_summary_tells_the_primary_measure_from_the_secondary() -> None:
    summary = format_evaluation_summary(_report())

    [primary] = [line for line in summary.splitlines() if "(primary)" in line]
    [secondary] = [line for line in summary.splitlines() if "(secondary)" in line]
    assert "equal text" in primary and "p = 0.007812" in primary and "is significant" in primary
    assert "recall@10" in secondary and "p = 0.5" in secondary and "not significant" in secondary


# -- threshold ----------------------------------------------------------------------------------------------------
@pytest.mark.parametrize(
    ("threshold", "mean", "reached"),
    [
        (0.4, F(1, 2), True),
        (0.5, F(1, 2), True),
        (0.6, F(1, 2), False),
        (0.9, F(9, 10), True),  # the nearest binary fraction to 0.9 is above 9/10
        (0.6666666666666666, F(2, 3), True),  # as the JSON shows it
        (None, F(1, 2), None),
    ],
)
def test_ac_004_11_the_threshold_is_reached_when_the_mean_is_equal_or_higher(
    threshold: float | None, mean: Fraction, reached: bool | None
) -> None:
    measured = replace(RESULT, metrics={**RESULT.metrics, "recall_at_10": replace(WIDE, mean=mean)})

    report = _report(threshold=threshold, strategies={FIXED: measured})

    data = report.to_json()["threshold"]
    assert (data["value"], data["measured"]["mean"], data["reached"]) == (threshold, float(mean), reached)
    lines = "\n".join(line for line in format_evaluation_summary(report).splitlines() if "threshold" in line.lower())
    if threshold is None:
        assert "none is set" in lines.lower() or "no quality threshold" in lines.lower()
    else:
        assert_shows(lines, threshold)
        assert ("not reached" in lines) is not reached


@pytest.mark.parametrize("threshold", [None, 0.1])
def test_ac_004_11_an_incomplete_report_does_not_check_the_threshold(threshold: float | None) -> None:
    report = _report(threshold=threshold, left_out=[GONE])

    assert report.to_json()["threshold"]["reached"] is None
    assert "cannot be used to set or check" in _message(report, "threshold_not_applicable")
    assert "reached" not in format_evaluation_summary(report)


# -- summary ------------------------------------------------------------------------------------------------------
def test_ac_004_07_the_summary_shows_where_passages_were_lost() -> None:
    summary = format_evaluation_summary(_report())

    for stage in STAGES:
        assert re.search(rf"^\s+{stage}: 0\.500 \[0\.250, 0\.750\]", summary, re.MULTILINE), summary
    assert "ranked_lower 1" in summary and "embedded only in part: 1" in summary
    assert "25.0%" in summary and "1234.5" in summary


def test_ac_004_03_the_summary_lists_the_items_left_out() -> None:
    summary = format_evaluation_summary(_report(left_out=[GONE]))

    [line] = [line for line in summary.splitlines() if "gone" in line and "- " in line]
    assert "document_not_stored" in line and GONE.source_url in line


# -- version of the code ------------------------------------------------------------------------------------------
def _git(directory: Path, *args: str) -> str:
    command = ["git", "-c", "user.name=Test", "-c", "user.email=test@example.test", "-C", str(directory), *args]
    return subprocess.run(command, capture_output=True, text=True, check=True).stdout.strip()


@pytest.fixture
def package(tmp_path: Path) -> Path:
    """A repository with a committed package and a file beside it."""
    directory = tmp_path / "src" / "package"
    directory.mkdir(parents=True)
    (directory / "__init__.py").write_text("one = 1\n", encoding="utf-8")
    (tmp_path / "notes.md").write_text("notes\n", encoding="utf-8")
    _git(tmp_path, "init", "--quiet")
    _git(tmp_path, "add", ".")
    _git(tmp_path, "commit", "--quiet", "-m", "first")
    return directory


def test_ac_004_10_commit_and_modified_flag_of_a_checkout(package: Path) -> None:
    head = _git(package, "rev-parse", "HEAD")
    assert code_version(package) == CodeVersion(__version__, head, False)

    (package.parents[1] / "notes.md").write_text("other notes\n", encoding="utf-8")
    assert code_version(package) == CodeVersion(__version__, head, False), "it is not code of the package"

    (package / "__init__.py").write_text("one = 2\n", encoding="utf-8")
    assert code_version(package) == CodeVersion(__version__, head, True)


def test_ac_004_10_a_new_file_in_the_package_is_a_modification(package: Path) -> None:
    (package / "new.py").write_text("two = 2\n", encoding="utf-8")

    assert code_version(package).modified is True


def test_ac_004_10_no_commit_outside_a_checkout(tmp_path: Path, package: Path) -> None:
    """AC-004-10: also for a copy installed inside a repository, as in `.venv`, which is not the code of its commit."""
    installed = tmp_path / ".venv" / "package"
    installed.mkdir(parents=True)
    (installed / "__init__.py").write_text("one = 1\n", encoding="utf-8")

    assert code_version(installed) == CodeVersion(__version__, None, None)


def test_ac_004_10_no_commit_without_git(package: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("PATH", "")

    assert code_version(package) == CodeVersion(__version__, None, None)
