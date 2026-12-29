"""`offshore-rag embed`: strategies, exit codes and fatal checks (spec 003 T07)."""

from __future__ import annotations

from pathlib import Path

import psycopg
import pytest

from offshore_rag.retrieval.store import RetrievalStore
from tests.conftest import PgSchema, migrate_schema
from tests.support.ingest import EXIT_FATAL, EXIT_OK, assert_exit
from tests.support.models import EMBED_MODEL, ModelDoubles
from tests.support.retrieval import RetrievalEnv, Seed, closed_connection, doc_url
from tests.support.structure import FIXED, STRUCTURE


@pytest.fixture
def offline(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> RetrievalEnv:
    monkeypatch.chdir(tmp_path)  # no stray .env file
    return RetrievalEnv(ModelDoubles(), monkeypatch)


@pytest.fixture
def env(offline: RetrievalEnv, postgres: PgSchema) -> RetrievalEnv:
    migrate_schema(postgres)
    offline.pg = postgres
    offline.setenv("DATABASE_URL", postgres.url)
    return offline


def test_an_unknown_strategy_exits_1_before_the_database(offline: RetrievalEnv) -> None:
    connection = closed_connection()  # reaching it would name the port in the error
    offline.setenv("DATABASE_URL", connection.url)

    run = offline.embed(FIXED, "nope")

    assert_exit(run, EXIT_FATAL)
    assert "unknown strategy nope" in run.output
    assert FIXED in run.output and STRUCTURE in run.output, "the available strategies are listed"
    assert connection.port not in run.output
    assert offline.models.loaded == []


@pytest.mark.integration
def test_the_default_is_every_stored_strategy(env: RetrievalEnv) -> None:
    env.add_document("a", ["one", "two"])
    env.add_document("a", ["one"], chunker=STRUCTURE)

    run = env.embed()

    assert_exit(run, EXIT_OK)
    assert set(env.embeddings()) == env.chunk_ids()
    assert f"{FIXED}\n  chunks embedded: 2\n" in run.stdout
    assert f"{STRUCTURE}\n  chunks embedded: 1\n" in run.stdout


@pytest.mark.integration
def test_strategy_limits_the_build_and_can_be_repeated(env: RetrievalEnv) -> None:
    fixed = env.add_document("a", ["one", "two"])
    env.add_document("a", ["one"], chunker=STRUCTURE)

    only_fixed = env.embed(FIXED)
    assert_exit(only_fixed, EXIT_OK)
    assert set(env.embeddings()) == set(fixed)
    assert STRUCTURE not in only_fixed.output

    both = env.embed(FIXED, STRUCTURE)
    assert_exit(both, EXIT_OK)
    assert f"{FIXED}\n  chunks embedded: 0\n  chunks that already had an embedding: 2\n" in both.stdout
    assert f"{STRUCTURE}\n  chunks embedded: 1\n  chunks that already had an embedding: 0\n" in both.stdout


@pytest.mark.integration
def test_ac_003_03_truncated_chunks_are_listed_and_the_exit_code_is_0(env: RetrievalEnv) -> None:
    """AC-003-03: a chunk over the input limit is not a failure."""
    env.models.input_limit = 3
    env.add_document("a", ["short", Seed("one two three four", ordinal=12)])

    run = env.embed()

    assert_exit(run, EXIT_OK)
    assert f"embedded from the part that fits: 1\n    ordinal 12 of {doc_url('a')}\n" in run.stdout


@pytest.mark.integration
def test_ac_003_10_an_empty_corpus_is_fatal(env: RetrievalEnv) -> None:
    """AC-003-10: there is nothing to embed, and the message says which command comes first."""
    run = env.embed()

    assert_exit(run, EXIT_FATAL)
    assert "no chunks stored in the database" in run.output and "offshore-rag ingest" in run.output
    assert env.models.loaded == []


@pytest.mark.integration
def test_ac_003_10_a_named_strategy_without_chunks_gives_the_step_that_fixes_it(env: RetrievalEnv) -> None:
    """AC-003-10: `rechunk` builds the chunks of stored documents, and with an empty corpus only `ingest` helps."""
    empty = env.embed(STRUCTURE)
    env.add_document("a", ["one"])
    not_chunked = env.embed(STRUCTURE)

    for run, step, other in ((empty, "ingest", "rechunk"), (not_chunked, "rechunk", "ingest")):
        assert_exit(run, EXIT_FATAL)
        assert STRUCTURE in run.output, run.describe()
        assert f"offshore-rag {step}" in run.output and other not in run.output, run.describe()
    assert env.models.loaded == []


@pytest.mark.integration
def test_ac_003_11_a_model_failure_prints_the_error_and_no_summary(env: RetrievalEnv) -> None:
    """AC-003-11: the fatal message has the model and the chunks left."""
    env.add_document("a", ["one", "two"])
    env.models.fails_to_run = {"embedding"}

    run = env.embed()

    assert_exit(run, EXIT_FATAL)
    assert "error: " in run.output and EMBED_MODEL in run.output and "2 chunk(s) are left" in run.output
    assert run.stdout == ""


@pytest.mark.integration
def test_a_database_error_during_the_build_is_fatal_without_the_password(env: RetrievalEnv) -> None:
    env.add_document("a", ["one"])

    def fail(*args: object) -> int:
        raise psycopg.OperationalError("the connection was lost")

    env.monkeypatch.setattr(RetrievalStore, "save_embeddings", fail)

    run = env.embed()

    assert_exit(run, EXIT_FATAL)
    assert "database error during embed" in run.output and "the connection was lost" in run.output
    assert "rag:rag" not in run.output
