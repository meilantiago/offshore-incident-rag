"""`offshore-rag search`: order of the checks, exit codes, logs and encodings (spec 003 T11)."""

from __future__ import annotations

import json
from pathlib import Path

import psycopg
import pytest
from typer.testing import CliRunner

from offshore_rag.cli import app
from offshore_rag.retrieval.store import RetrievalStore
from tests.conftest import PgSchema, migrate_schema
from tests.support.ingest import EXIT_FATAL, EXIT_OK, assert_exit
from tests.support.models import EMBEDDING, RERANKING, ModelDoubles
from tests.support.retrieval import RetrievalEnv, closed_connection
from tests.support.structure import STRUCTURE

SECRET_QUERY = "zanzibar crane"  # its first word is in no chunk


@pytest.fixture
def offline(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> RetrievalEnv:
    monkeypatch.chdir(tmp_path)  # no stray .env file
    for name in ("LOG_FORMAT", "SEARCH_RERANK", "SEARCH_CANDIDATES"):
        monkeypatch.delenv(name, raising=False)
    return RetrievalEnv(ModelDoubles(), monkeypatch)


@pytest.fixture
def unmigrated(offline: RetrievalEnv, postgres: PgSchema) -> RetrievalEnv:
    offline.pg = postgres
    offline.setenv("DATABASE_URL", postgres.url)
    return offline


@pytest.fixture
def env(unmigrated: RetrievalEnv) -> RetrievalEnv:
    migrate_schema(unmigrated.db)
    return unmigrated


@pytest.fixture
def corpus(env: RetrievalEnv) -> RetrievalEnv:
    env.add_document("a", ["The crane failed at ≥ 45°.", "A valve leaked gas."])
    assert_exit(env.embed(), EXIT_OK)
    return env


# -- order of the checks ------------------------------------------------------------------------------------------
@pytest.mark.parametrize("args", [("crane", "--limit", "0"), (" ",), ("crane", "--strategy", "nope")])
def test_ac_003_09_invalid_input_exits_1_before_the_database(offline: RetrievalEnv, args: tuple[str, ...]) -> None:
    """AC-003-09: 1 and not the 2 of a usage error; the database, which is unreachable, is not in the message."""
    connection = closed_connection()
    offline.setenv("DATABASE_URL", connection.url)

    run = offline.run("search", *args)

    assert_exit(run, EXIT_FATAL)
    assert run.output.startswith("error: ") and connection.port not in run.output
    assert run.stdout == ""


@pytest.mark.integration
def test_ac_003_12_the_schema_is_checked_before_the_coverage(unmigrated: RetrievalEnv) -> None:
    """AC-003-12: no table exists yet, and the error is about the migrations."""
    run = unmigrated.search("crane")

    assert_exit(run, EXIT_FATAL)
    assert "offshore-rag db migrate" in run.output
    assert unmigrated.models.loaded == []


@pytest.mark.integration
def test_ac_003_10_the_coverage_is_checked_before_the_models(env: RetrievalEnv) -> None:
    """AC-003-10: a strategy that cannot be searched does not wait for a model that would also fail."""
    env.models.fails_to_load = {EMBEDDING, RERANKING}
    env.add_document("a", ["The crane failed."])

    run = env.search("crane", "--strategy", STRUCTURE)

    assert_exit(run, EXIT_FATAL)
    assert STRUCTURE in run.output and "offshore-rag rechunk" in run.output
    assert env.models.loaded == []


# -- output -------------------------------------------------------------------------------------------------------
@pytest.mark.integration
def test_ac_003_04_json_is_the_only_thing_on_standard_output(corpus: RetrievalEnv) -> None:
    """AC-003-04: the log goes to standard error."""
    run = corpus.search("crane", "--json")

    assert_exit(run, EXIT_OK)
    assert json.loads(run.stdout)["query"] == "crane"
    assert "search.completed" in run.output and "search.completed" not in run.stdout


@pytest.mark.integration
@pytest.mark.parametrize("output", [(), ("--json",)], ids=["text", "json"])
def test_ac_003_04_output_redirected_with_another_encoding(corpus: RetrievalEnv, output: tuple[str, ...]) -> None:
    """AC-003-04: Windows gives a redirected output an encoding without this character; it is written as UTF-8."""
    corpus.models.install(corpus.monkeypatch)

    result = CliRunner(charset="cp1252").invoke(app, ["search", "crane", *output])

    assert result.exit_code == EXIT_OK, result.exception
    text = result.stdout_bytes.decode("utf-8")
    shown = json.loads(text)["results"][0]["text"] if output else text
    assert "The crane failed at ≥ 45°." in shown


# -- logs and errors ----------------------------------------------------------------------------------------------
@pytest.mark.integration
@pytest.mark.parametrize("log_format", ["console", "json"])
def test_the_query_is_never_logged(corpus: RetrievalEnv, log_format: str) -> None:
    corpus.setenv("LOG_FORMAT", log_format)

    run = corpus.search(SECRET_QUERY)

    assert_exit(run, EXIT_OK)
    [event] = [line for line in run.output.splitlines() if "search.completed" in line]
    assert "zanzibar" not in run.output, "the text output does not repeat the query either"
    if log_format == "json":
        logged = json.loads(event)
        assert (logged["lexical_candidates"], logged["semantic_candidates"], logged["results"]) == (1, 2, 2)
        assert logged["durations_ms"]["total"] > 0


@pytest.mark.integration
@pytest.mark.parametrize("stage", [EMBEDDING, RERANKING])
def test_ac_003_11_a_model_failure_prints_only_the_error(corpus: RetrievalEnv, stage: str) -> None:
    """AC-003-11: nothing on standard output, and no query in the message."""
    corpus.models.fails_to_run = {stage}

    run = corpus.search(SECRET_QUERY)

    assert_exit(run, EXIT_FATAL)
    assert run.stdout == ""
    assert run.output.startswith(f"error: the {stage} model ")
    assert "zanzibar" not in run.output


@pytest.mark.integration
def test_a_database_error_during_the_search_is_fatal_without_the_password(corpus: RetrievalEnv) -> None:
    def fail(*args: object) -> list[int]:
        raise psycopg.OperationalError("the connection was lost")

    corpus.monkeypatch.setattr(RetrievalStore, "semantic_ranking", fail)

    run = corpus.search(SECRET_QUERY)

    assert_exit(run, EXIT_FATAL)
    assert run.stdout == ""
    assert "database error during search" in run.output and "the connection was lost" in run.output
    assert "rag:rag" not in run.output and "zanzibar" not in run.output
