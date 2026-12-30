"""AC-003-09 to AC-003-12: when `offshore-rag search` cannot run, or can only search part of the corpus."""

from __future__ import annotations

import re
import sys
from types import ModuleType, SimpleNamespace
from typing import Any

import pytest

from tests.support.ingest import EXIT_OK, EXIT_PARTIAL, assert_exit
from tests.support.models import EMBEDDING, MODEL_NAMES, RERANKING
from tests.support.retrieval import (
    RetrievalEnv,
    Seed,
    assert_fatal_without_results,
    assert_names_connection,
    assert_notice_in_text,
    closed_connection,
    found_by,
    limited_connection,
    migrate_to_0002,
    notice,
    notice_codes,
    numbers,
)
from tests.support.structure import FIXED, STRUCTURE

TEXTS = ("The crane boom failed.", "A valve leaked gas.", "Two workers were injured.")


# -- AC-003-09 --------------------------------------------------------------------------------------------------
@pytest.mark.parametrize(
    ("args", "named"),
    [
        pytest.param(("",), ("query",), id="empty query"),
        pytest.param((" \t\n ",), ("query",), id="blank query"),
        pytest.param(("crane", "--limit", "0"), ("limit", "0"), id="limit 0"),
        pytest.param(("crane", "--limit", "-1"), ("limit", "-1"), id="limit -1"),
        pytest.param(
            ("crane", "--strategy", "by_magic"), ("strategy", "by_magic", FIXED, STRUCTURE), id="unknown strategy"
        ),
    ],
)
def test_ac_003_09_invalid_input_is_fatal_before_database_and_models(
    offline: RetrievalEnv, args: tuple[str, ...], named: tuple[str, ...]
) -> None:
    """AC-003-09: the error names the invalid input, not the database, which is unreachable here."""
    connection = closed_connection()
    offline.setenv("DATABASE_URL", connection.url)

    run = offline.run("search", *args)

    assert_fatal_without_results(run)
    for part in named:
        assert part in run.output.lower(), f"the error does not name {part!r}\n{run.describe()}"
    assert connection.port not in run.output and connection.dbname not in run.output, "the database was read"
    assert offline.models.loaded == []


# -- AC-003-10 --------------------------------------------------------------------------------------------------
@pytest.mark.integration
def test_ac_003_10_empty_corpus_is_fatal(env: RetrievalEnv) -> None:
    """AC-003-10: nothing ingested → fatal; the error says that the corpus is empty and to run `ingest`."""
    run = env.search("crane")

    assert_fatal_without_results(run)
    assert re.search(r"(?i)empty|no documents", run.output), run.describe()
    assert re.search(r"\bingest\b", run.output), run.describe()


@pytest.mark.integration
def test_ac_003_10_strategy_without_chunks_is_fatal(env: RetrievalEnv) -> None:
    """AC-003-10: documents without chunks of the searched strategy → fatal; names it and the step, `rechunk`."""
    env.add_document("a", TEXTS)
    assert_exit(env.embed(), EXIT_OK)

    run = env.search("crane", "--strategy", STRUCTURE)

    assert_fatal_without_results(run, TEXTS)
    assert STRUCTURE in run.output and re.search(r"\brechunk\b", run.output), run.describe()


@pytest.mark.integration
def test_ac_003_10_strategy_without_embeddings_is_fatal(env: RetrievalEnv) -> None:
    """AC-003-10: no embedding for the searched strategy, although another has them → fatal; says to run `embed`."""
    env.add_document("a", TEXTS)
    env.add_document("a", [Seed(TEXTS[0], "17. FINDINGS")], chunker=STRUCTURE)
    assert_exit(env.embed(STRUCTURE), EXIT_OK)

    run = env.search("crane")

    assert_fatal_without_results(run, TEXTS)
    assert FIXED in run.output and re.search(r"(?i)\bembeddings?\b", run.output), run.describe()
    assert re.search(r"\bembed\b", run.output), run.describe()


@pytest.mark.integration
@pytest.mark.parametrize(
    ("column", "older"),
    [("model", "test-org/previous-model"), ("revision", "c3" * 20), ("text_form", "text-only/0")],
)
def test_ac_003_10_embeddings_of_another_configuration_are_fatal(env: RetrievalEnv, column: str, older: str) -> None:
    """AC-003-10: embeddings only from another model, version or embedded text → fatal; names the stored and the
    current configuration, and `embed` fixes it."""
    ids = env.add_document("a", TEXTS)
    assert_exit(env.embed(), EXIT_OK)
    current = env.db.scalar(f"SELECT {column} FROM embedding_configs")
    env.db.conn.execute(f"UPDATE embedding_configs SET {column} = %s", (older,))

    run = env.search("crane")

    assert_fatal_without_results(run, TEXTS)
    for name, value in (("stored", older), ("current", current)):
        shown = value[:7] if column == "revision" else value  # a commit may be shortened
        assert shown in run.output, f"the {name} {column} is not named\n{run.describe()}"
    assert re.search(r"\bembed\b", run.output), run.describe()

    assert_exit(env.embed(), EXIT_OK)
    assert set(found_by(env.search_json("crane"))) == set(ids)


@pytest.mark.integration
def test_ac_003_10_partial_embeddings_give_results_a_warning_and_exit_3(env: RetrievalEnv) -> None:
    """AC-003-10: some chunks of the searched strategy lack embeddings → results, how many chunks and documents
    semantic search could not see, exit 3."""
    env.add_document("a", TEXTS)
    # Chunks of another strategy never count.
    env.add_document("a", [Seed(f"Part {i}.", "17. FINDINGS") for i in range(9)], chunker=STRUCTURE)
    assert_exit(env.embed(FIXED), EXIT_OK)
    assert "partial_embeddings" not in notice_codes(env.search_json("crane"))
    unseen = env.add_document("b", ["The turnbuckle broke.", "The hose burst.", "The pump stopped.", "Mud was lost."])
    unseen += env.add_document("c", ["The deck was wet.", "The light was poor.", "The radio was off."])

    payload = env.search_json("turnbuckle", code=EXIT_PARTIAL)
    run = env.search("turnbuckle")

    assert found_by(payload)[unseen[0]] == {"lexical"}
    assert any("semantic" in by for by in found_by(payload).values())
    assert {7, 2} <= set(numbers(notice(payload, "partial_embeddings"))), "7 chunks of 2 documents"
    assert_exit(run, EXIT_PARTIAL)
    assert_notice_in_text(run, payload, "partial_embeddings")
    assert "The turnbuckle broke." in run.stdout


# -- AC-003-11 --------------------------------------------------------------------------------------------------
@pytest.mark.integration
@pytest.mark.parametrize("output", [(), ("--json",)], ids=["text", "json"])
@pytest.mark.parametrize("when", ["fails_to_load", "fails_to_run"])
@pytest.mark.parametrize("stage", [EMBEDDING, RERANKING])
def test_ac_003_11_model_failure_is_fatal_without_partial_results(
    env: RetrievalEnv, stage: str, when: str, output: tuple[str, ...]
) -> None:
    """AC-003-11: either model failing to load or to run → fatal, model and stage named, no partial search."""
    env.add_document("a", TEXTS)
    assert_exit(env.embed(), EXIT_OK)
    setattr(env.models, when, {stage})

    run = env.search("crane", *output)

    assert_fatal_without_results(run, TEXTS)
    assert MODEL_NAMES[stage] in run.output, f"the model is not named\n{run.describe()}"
    assert stage in run.output.lower(), f"the stage is not named\n{run.describe()}"


@pytest.mark.integration
@pytest.mark.parametrize(
    ("command", "missing"),
    [(("search", "crane"), EMBEDDING), (("search", "crane"), RERANKING), (("embed",), EMBEDDING)],
    ids=["search-embedding", "search-reranking", "embed-embedding"],
)
def test_ac_003_11_missing_model_files_name_the_download_command(
    env: RetrievalEnv, command: tuple[str, ...], missing: str
) -> None:
    """AC-003-11: model files not on the machine → fatal, nothing is downloaded, and the error names the model and
    `models download`. The production loader runs, against a library that finds no local files."""
    env.add_document("a", TEXTS)
    if command[0] == "search":
        assert_exit(env.embed(), EXIT_OK)
    requested = _library_without_model_files(env.monkeypatch)
    env.models.real_loaders = {missing}

    run = env.run(*command)

    assert_fatal_without_results(run, TEXTS)
    assert "models download" in run.output, run.describe()
    assert MODEL_NAMES[missing] in run.output, run.describe()
    assert requested, "the production loader did not ask the library for the model"
    assert all(kwargs.get("local_files_only") is True for kwargs in requested), "a download was allowed"


def _library_without_model_files(monkeypatch: pytest.MonkeyPatch) -> list[dict[str, Any]]:
    """Stub `sentence_transformers` (and `torch`, for the choice of device) as on a machine that has the packages but
    not the model files; returns the arguments of every model requested."""
    requested: list[dict[str, Any]] = []

    def no_local_files(*args: object, **kwargs: Any) -> None:
        requested.append(kwargs)
        raise OSError("we couldn't find the files in the local cache")

    library: Any = ModuleType("sentence_transformers")
    library.SentenceTransformer = library.CrossEncoder = no_local_files
    torch: Any = ModuleType("torch")
    torch.cuda = SimpleNamespace(is_available=lambda: False)
    torch.float32 = "float32"
    monkeypatch.setitem(sys.modules, "sentence_transformers", library)
    monkeypatch.setitem(sys.modules, "torch", torch)
    for name in ("HF_HUB_OFFLINE", "HF_HUB_DISABLE_TELEMETRY"):
        monkeypatch.setenv(name, "1")  # the loader sets them in this process: restored after the test
    return requested


# -- AC-003-12 --------------------------------------------------------------------------------------------------
def test_ac_003_12_search_with_unreachable_database_is_fatal(offline: RetrievalEnv) -> None:
    """AC-003-12: Postgres unreachable → fatal before loading any model, connection named without the password."""
    connection = closed_connection()
    offline.setenv("DATABASE_URL", connection.url)

    run = offline.search("crane")

    assert_fatal_without_results(run)
    assert_names_connection(run, connection)
    assert offline.models.loaded == []


@pytest.mark.integration
@pytest.mark.parametrize("schema", ["missing", "before_0003"])
def test_ac_003_12_search_with_unmigrated_schema_is_fatal(
    unmigrated: RetrievalEnv, limited_role: tuple[str, str], schema: str
) -> None:
    """AC-003-12: schema missing or not fully migrated → fatal before loading any model, and it does not migrate."""
    role, password = limited_role
    if schema == "before_0003":
        migrate_to_0002(unmigrated.db, role, unmigrated.monkeypatch)
    connection = limited_connection(unmigrated.db, role, password)
    unmigrated.setenv("DATABASE_URL", connection.url)

    run = unmigrated.search("crane")

    assert_fatal_without_results(run)
    assert_names_connection(run, connection)
    assert re.search(r"schema|migrat", run.output, re.IGNORECASE), run.describe()
    assert unmigrated.models.loaded == []
    assert not unmigrated.db.table_exists("chunk_embeddings"), "search must not migrate by itself"
