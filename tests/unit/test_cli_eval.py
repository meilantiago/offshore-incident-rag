"""`offshore-rag eval retrieval` and `eval check`: exit codes, files, logs and encodings (spec 004 T12)."""

from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path

import psycopg
import pytest
from typer.testing import CliRunner

from offshore_rag import cli
from offshore_rag.evaluation.report import EvaluationReport
from offshore_rag.retrieval.store import RetrievalStore
from tests.evaluation.conftest import env, ev, offline, offline_eval, unmigrated  # noqa: F401
from tests.support.evaluation import EvalEnv, add_ladder, assert_no_question, make_item, quote, step
from tests.support.ingest import EXIT_FATAL, EXIT_OK, EXIT_PARTIAL, assert_exit

GOOD = make_item("first", step(1))
ACCENTED = "bogotá-≥1"  # not in cp1252
GONE = make_item(ACCENTED, quote("never-stored", 1, "any words"))


@pytest.fixture
def ladder(ev: EvalEnv) -> EvalEnv:  # noqa: F811
    add_ladder(ev)
    return ev


def _redirected(environment: EvalEnv, *args: str) -> tuple[int, str]:
    """The command with its output redirected as on Windows; what it wrote has to be UTF-8."""
    environment.models.install(environment.monkeypatch)
    result = CliRunner(charset="cp1252").invoke(cli.app, list(args))
    assert result.exception is None or isinstance(result.exception, SystemExit), repr(result.exception)
    return result.exit_code, result.stdout_bytes.decode("utf-8")


# -- exit codes and files -----------------------------------------------------------------------------------------
@pytest.mark.integration
def test_ac_004_04_a_complete_evaluation_exits_0_and_names_its_report(ladder: EvalEnv) -> None:
    ladder.ready(GOOD)

    run, report = ladder.evaluate(EXIT_OK)

    [name] = ladder.report_files()
    assert run.stdout.splitlines()[-1] == f"Report: {Path('data') / 'reports' / name}"
    assert report["complete"] is True
    assert datetime.fromisoformat(report["generated_at"]).utcoffset() is not None


@pytest.mark.integration
def test_ac_004_03_an_incomplete_evaluation_exits_3(ladder: EvalEnv) -> None:
    ladder.ready(GOOD, GONE)

    _, report = ladder.evaluate(EXIT_PARTIAL)

    assert [r["id"] for r in report["left_out"]] == [ACCENTED]


def test_ac_004_02_the_files_are_read_before_the_database(offline_eval: EvalEnv) -> None:  # noqa: F811
    offline_eval.write_valid_inputs()
    offline_eval.write_golden()  # no item
    connection = offline_eval.unreachable_database()

    run = offline_eval.evaluate_fatal()

    assert run.output.startswith("error: ") and run.stdout == ""
    assert connection.port not in run.output


@pytest.mark.integration
def test_ac_004_09_a_database_error_on_a_question_writes_no_report(ladder: EvalEnv) -> None:
    """AC-004-09: the item is named by its id, and neither the question nor the password is printed."""
    ladder.ready(GOOD)

    def fail(*args: object) -> list[int]:
        raise psycopg.OperationalError("the connection was lost")

    ladder.monkeypatch.setattr(RetrievalStore, "semantic_ranking", fail)

    run = ladder.evaluate_fatal()

    assert run.stdout == ""
    assert "item first" in run.output and "the connection was lost" in run.output
    assert "rag:rag" not in run.output
    assert_no_question(run.output)


@pytest.mark.integration
def test_ac_004_09_a_database_error_before_the_questions_writes_no_report(ladder: EvalEnv) -> None:
    ladder.ready(GOOD)

    def fail(*args: object) -> None:
        raise psycopg.OperationalError("the connection was lost")

    ladder.monkeypatch.setattr(RetrievalStore, "coverage", fail)

    run = ladder.evaluate_fatal()

    assert "database error during eval retrieval" in run.output and "the connection was lost" in run.output
    assert "rag:rag" not in run.output


@pytest.mark.integration
def test_a_report_that_cannot_be_written_is_fatal(ladder: EvalEnv) -> None:
    ladder.ready(GOOD)

    def fail(report: EvaluationReport, data_dir: Path) -> Path:
        raise PermissionError("the folder is read-only")

    ladder.monkeypatch.setattr(cli, "write_evaluation_report", fail)

    run = ladder.run("eval", "retrieval")

    assert_exit(run, EXIT_FATAL)
    assert "cannot write the report" in run.output and "the folder is read-only" in run.output


# -- logs ---------------------------------------------------------------------------------------------------------
@pytest.mark.integration
def test_ac_004_10_one_event_with_counts_and_durations(ladder: EvalEnv) -> None:
    ladder.setenv("LOG_FORMAT", "json")
    ladder.ready(GOOD, make_item("eleventh", step(11)), make_item("no-support", unsupported=True))

    run, _ = ladder.evaluate()

    logged = [json.loads(line) for line in run.output.splitlines() if line.startswith("{")]
    [event] = logged
    assert event["event"] == "evaluation.completed"
    assert (event["items"], event["evaluated"], event["unsupported"], event["documents"]) == (3, 2, 1, 3)
    assert event["durations_ms"]["total"] > 0
    assert "evaluation.completed" not in run.stdout, "the log goes to standard error"
    assert_no_question(run.output)


# -- output redirected with another encoding ----------------------------------------------------------------------
@pytest.mark.integration
@pytest.mark.parametrize("command", ["retrieval", "check"])
def test_output_redirected_with_another_encoding(ladder: EvalEnv, command: str) -> None:
    """Windows gives a redirected output an encoding without this character; it is written as UTF-8."""
    ladder.ready(GOOD, GONE)

    exit_code, text = _redirected(ladder, "eval", command)

    assert exit_code == EXIT_PARTIAL
    assert f"- {ACCENTED}: document_not_stored" in text
