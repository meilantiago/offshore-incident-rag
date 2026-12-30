"""AC-003-10, AC-003-11, AC-003-12: when `offshore-rag embed` cannot run or stops halfway."""

from __future__ import annotations

import re

import pytest

from tests.support.ingest import EXIT_FATAL, EXIT_OK, assert_exit
from tests.support.models import EMBED_MODEL, EMBEDDING
from tests.support.retrieval import (
    RetrievalEnv,
    assert_names_connection,
    closed_connection,
    limited_connection,
    migrate_to_0002,
    numbers,
)
from tests.support.structure import STRUCTURE

pytestmark = pytest.mark.integration


def test_ac_003_10_strategy_without_chunks_is_fatal(env: RetrievalEnv) -> None:
    """AC-003-10: building embeddings for a strategy with no chunks exits with the fatal code and names it."""
    env.add_document("a", ["The crane boom failed."])

    run = env.embed(STRUCTURE)

    assert_exit(run, EXIT_FATAL)
    assert STRUCTURE in run.output, run.describe()
    assert env.embeddings() == {}


def test_ac_003_11_model_that_cannot_be_loaded_is_fatal(env: RetrievalEnv) -> None:
    """AC-003-11: the build exits with the fatal code, names the model and says how many chunks are left."""
    env.add_document("a", [f"Finding {i}." for i in range(7)])
    env.models.fails_to_load = {EMBEDDING}

    run = env.embed()

    assert_exit(run, EXIT_FATAL)
    assert EMBED_MODEL in run.output and EMBEDDING in run.output.lower(), run.describe()
    assert 7 in numbers(run.output), f"chunks left are not reported\n{run.describe()}"
    assert env.embeddings() == {}


def test_ac_003_11_failure_during_the_build_keeps_what_was_stored(env: RetrievalEnv) -> None:
    """AC-003-11: the model fails halfway → fatal code, stored embeddings stay valid, chunks left are reported."""
    done = env.add_document("done", ["The crane boom failed.", "A valve leaked gas.", "Two workers were injured."])
    assert_exit(env.embed(), EXIT_OK)
    before = env.embeddings()
    pending = env.add_document("pending", [f"Finding {i}: the storm raised waves." for i in range(70)])
    env.models.stop_after_batches = 1

    run = env.embed()

    assert_exit(run, EXIT_FATAL)
    assert EMBED_MODEL in run.output and EMBEDDING in run.output.lower(), run.describe()
    after = env.embeddings()
    assert {i: after[i] for i in done} == before, "embeddings of earlier builds must stay"
    left = len(done) + len(pending) - len(after)
    assert 0 < left < len(pending), "the batch finished before the failure is stored"
    assert left in numbers(run.output), f"{left} chunks are left\n{run.describe()}"


# -- AC-003-12 --------------------------------------------------------------------------------------------------
def test_ac_003_12_embed_with_unreachable_database_is_fatal(offline: RetrievalEnv) -> None:
    """AC-003-12: Postgres unreachable → fatal before loading any model, connection named without the password."""
    connection = closed_connection()
    offline.setenv("DATABASE_URL", connection.url)

    run = offline.embed()

    assert_exit(run, EXIT_FATAL)
    assert_names_connection(run, connection)
    assert offline.models.loaded == []


@pytest.mark.parametrize("schema", ["missing", "before_0003"])
def test_ac_003_12_embed_with_unmigrated_schema_is_fatal(
    unmigrated: RetrievalEnv, limited_role: tuple[str, str], schema: str
) -> None:
    """AC-003-12: schema missing or not fully migrated → fatal before loading any model, and it does not migrate."""
    role, password = limited_role
    if schema == "before_0003":
        migrate_to_0002(unmigrated.db, role, unmigrated.monkeypatch)
    connection = limited_connection(unmigrated.db, role, password)
    unmigrated.setenv("DATABASE_URL", connection.url)

    run = unmigrated.embed()

    assert_exit(run, EXIT_FATAL)
    assert_names_connection(run, connection)
    assert re.search(r"schema|migrat", run.output, re.IGNORECASE), run.describe()
    assert unmigrated.models.loaded == []
    assert not unmigrated.db.table_exists("chunk_embeddings"), "embed must not migrate by itself"
