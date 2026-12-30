"""AC-004-09, and the evaluation in AC-004-02 and AC-004-03: when `offshore-rag eval retrieval` cannot measure, or can
only measure part of the golden set.

`evaluate_fatal` checks in every case that no report is written and that the earlier one keeps its bytes.
"""

from __future__ import annotations

import re
from collections.abc import Callable

import pytest

from tests.support.evaluation import (
    MALFORMED,
    STRATEGIES,
    EvalEnv,
    FailsOnQuestion,
    Files,
    add_ladder,
    assert_lists_mismatch,
    assert_metric,
    assert_names,
    assert_no_question,
    assert_stopped_before_database_and_models,
    made_up_passage,
    make_item,
    manifest_bytes,
    manifest_entry,
    metric,
    page_cuts,
    quote,
    ranks,
    step,
    two_golden_files,
)
from tests.support.ingest import EXIT_OK, EXIT_PARTIAL, assert_exit
from tests.support.models import EMBEDDING, MODEL_NAMES, RERANKING, ModelDoubles
from tests.support.retrieval import (
    assert_names_connection,
    assert_notice_in_text,
    doc_url,
    limited_connection,
    migrate_to_0002,
)
from tests.support.structure import FIXED, STRUCTURE


# -- AC-004-02 --------------------------------------------------------------------------------------------------
@pytest.mark.parametrize(("change", "named"), MALFORMED)
def test_ac_004_02_evaluation_names_a_malformed_item(
    offline_eval: EvalEnv, change: Callable[[Files], None], named: tuple[str, ...]
) -> None:
    """AC-004-02: a malformed golden set → fatal before the database and the models, the item named, no report."""
    offline_eval.write_valid_inputs()
    offline_eval.write_golden()
    files = two_golden_files()
    change(files)
    offline_eval.write_files(offline_eval.golden_dir, files)
    connection = offline_eval.unreachable_database()

    run = offline_eval.evaluate_fatal()

    assert_names(run, named)
    assert_stopped_before_database_and_models(offline_eval, run, connection)


@pytest.mark.parametrize("state", ["missing", "empty"])
def test_ac_004_02_without_golden_set_the_candidates_are_not_used(offline_eval: EvalEnv, state: str) -> None:
    """AC-004-02: no golden set but candidates → fatal; the message says that a person has to review them."""
    offline_eval.write_thresholds()
    offline_eval.write_manifest([manifest_entry(doc_url("made-up-1"))])
    offline_eval.write_candidates(make_item("candidate-1", made_up_passage()))
    if state == "empty":
        offline_eval.write_files(offline_eval.golden_dir, {})
    connection = offline_eval.unreachable_database()

    run = offline_eval.evaluate_fatal()

    assert_names(run, (r"eval[/\\]golden", r"candidates", r"review", r"person"))
    assert_stopped_before_database_and_models(offline_eval, run, connection)


# -- AC-004-03 --------------------------------------------------------------------------------------------------
@pytest.mark.integration
def test_ac_004_03_items_that_no_longer_match_are_left_out_and_listed(ev: EvalEnv) -> None:
    """AC-004-03: both strategies are measured on the remaining items; each item left out is listed with its URL and
    cause, also when only one of its passages is wrong; the report is incomplete and the exit code is 3."""
    add_ladder(ev)
    unlike_the_page = {**step(3), "text": "words that the page does not have"}
    ev.ready(
        make_item("good-1", step(1)),
        make_item("gone", quote("never-stored", 1, "any words")),
        make_item("replaced", {**step(2), "sha256": "e5" * 32}),
        make_item("misquoted", unlike_the_page),
        make_item("half", step(4), unlike_the_page),
        make_item("good-11", step(11)),
    )

    run, report = ev.evaluate(EXIT_PARTIAL)

    district = step(1)["source_url"]
    expected = {
        ("gone", doc_url("never-stored"), "document_not_stored"),
        ("replaced", district, "hash_mismatch"),
        ("misquoted", district, "passage_not_on_page"),
        ("half", district, "passage_not_on_page"),
    }
    assert report["complete"] is False
    assert {(r["id"], r["source_url"], r["cause"]) for r in report["left_out"]} == expected
    assert len(report["left_out"]) == 4
    for item_id, url, cause in expected:
        assert_lists_mismatch(run, item_id, url, cause)
    assert_notice_in_text(run, report, "incomplete")
    counts = report["measured"]["golden_set"]
    assert (counts["items"], counts["evaluated"]) == (6, 2)
    # good-1 is found at 1 in both; good-11 at 11 in fixed_words and at ceil(11/2) = 6 in structure_aware.
    assert ranks(report, FIXED) == {"good-1": [1], "good-11": [11]}
    assert ranks(report, STRUCTURE) == {"good-1": [1], "good-11": [6]}
    assert_metric(metric(report, FIXED, "recall_at_10"), 1 / 2, 2)
    assert_metric(metric(report, STRUCTURE, "recall_at_10"), 1, 2)


@pytest.mark.integration
def test_ac_004_03_nothing_left_to_measure_is_fatal(ev: EvalEnv) -> None:
    """AC-004-03: when no item with passages matches the corpus, fatal and no report, also with unsupported items."""
    add_ladder(ev)
    ev.ready(
        make_item("gone", quote("never-stored", 1, "any words")),
        make_item("replaced", {**step(2), "sha256": "e5" * 32}),
        make_item("no-support", unsupported=True),
    )

    run = ev.evaluate_fatal()

    assert_names(run, ("gone", "replaced"))
    assert ev.models.loaded == []


# -- AC-004-09: database ----------------------------------------------------------------------------------------
def test_ac_004_09_unreachable_database_is_fatal(offline_eval: EvalEnv) -> None:
    """AC-004-09: Postgres unreachable → fatal, named without the password, no model loaded."""
    offline_eval.write_valid_inputs()
    connection = offline_eval.unreachable_database()

    run = offline_eval.evaluate_fatal()

    assert_names_connection(run, connection)
    assert offline_eval.models.loaded == []


@pytest.mark.integration
@pytest.mark.parametrize("schema", ["missing", "before_0003"])
def test_ac_004_09_unmigrated_schema_is_fatal(
    unmigrated_eval: EvalEnv, limited_role: tuple[str, str], schema: str
) -> None:
    """AC-004-09: a schema that is missing or not fully migrated → fatal, and the evaluation does not migrate it."""
    role, password = limited_role
    if schema == "before_0003":
        migrate_to_0002(unmigrated_eval.db, role, unmigrated_eval.monkeypatch)
    connection = limited_connection(unmigrated_eval.db, role, password)
    unmigrated_eval.setenv("DATABASE_URL", connection.url)
    unmigrated_eval.write_valid_inputs()

    run = unmigrated_eval.evaluate_fatal()

    assert_names_connection(run, connection)
    assert_names(run, (r"schema|migrat",))
    assert unmigrated_eval.models.loaded == []
    assert not unmigrated_eval.db.table_exists("chunk_embeddings")


# -- AC-004-09: corpus, chunks and embeddings -------------------------------------------------------------------
@pytest.mark.integration
def test_ac_004_09_empty_corpus_is_fatal(ev: EvalEnv) -> None:
    """AC-004-09: nothing ingested → fatal, says to run `ingest`."""
    ev.write_valid_inputs()

    run = ev.evaluate_fatal()

    assert_names(run, (r"empty|no documents", r"\bingest\b"))
    assert ev.models.loaded == []


@pytest.mark.integration
@pytest.mark.parametrize("strategy", STRATEGIES)
def test_ac_004_09_strategy_without_chunks_is_fatal(ev: EvalEnv, strategy: str) -> None:
    """AC-004-09: one of the two strategies has no chunks → fatal, names it and the step, `rechunk`."""
    [other] = [s for s in STRATEGIES if s != strategy]
    page = "The made-up barge left at dusk."
    ev.add_report("barge", [page], {other: page_cuts([page], (1,))})
    ev.ready(make_item("item-1", quote("barge", 1, "left at dusk")))

    run = ev.evaluate_fatal()

    assert_names(run, (strategy, r"\brechunk\b"))
    assert ev.models.loaded == []


@pytest.mark.integration
@pytest.mark.parametrize("strategy", STRATEGIES)
@pytest.mark.parametrize("problem", ["none", "all but one missing", "one missing", "another configuration"])
def test_ac_004_09_incomplete_embeddings_are_fatal(ev: EvalEnv, problem: str, strategy: str) -> None:
    """AC-004-09: a strategy without embeddings, with those of another configuration or with some missing, even one,
    → fatal, names the strategy and the step, `embed`. After `embed` the evaluation runs."""
    add_ladder(ev)
    ev.ready(make_item("first", step(1)))
    mine = "chunk_id IN (SELECT id FROM chunks WHERE chunker = %s)"
    # The chunk that is not embedded, or the only one that is, holds no golden passage.
    last = ev.db.scalar("SELECT min(id) FROM chunks WHERE chunker = %s", (strategy,))
    if problem == "none":
        ev.db.conn.execute(f"DELETE FROM chunk_embeddings WHERE {mine}", (strategy,))
    elif problem == "all but one missing":
        ev.db.conn.execute(f"DELETE FROM chunk_embeddings WHERE {mine} AND chunk_id <> %s", (strategy, last))
    elif problem == "one missing":
        ev.db.conn.execute("DELETE FROM chunk_embeddings WHERE chunk_id = %s", (last,))
    else:
        older = ev.db.scalar(
            "INSERT INTO embedding_configs (model, revision, text_form, dimension) "
            "SELECT 'test-org/previous-model', revision, text_form, dimension FROM embedding_configs RETURNING id"
        )
        ev.db.conn.execute(f"UPDATE chunk_embeddings SET config_id = %s WHERE {mine}", (older, strategy))

    run = ev.evaluate_fatal()

    assert_names(run, (strategy, r"embedding", r"\bembed\b"))
    assert ev.models.loaded == []
    assert_exit(ev.embed(), EXIT_OK)
    ev.evaluate(EXIT_OK)


@pytest.mark.integration
@pytest.mark.parametrize("strategy", STRATEGIES)
def test_ac_004_09_chunk_that_is_not_in_its_pages_is_fatal(ev: EvalEnv, strategy: str) -> None:
    """AC-004-09: a chunk of a golden document whose text is not in the stored pages → fatal, says to run `rechunk`.
    It is not the chunk of the golden passage: any of them shows that the chunk set is not of these pages."""
    add_ladder(ev)
    ev.ready(make_item("first", step(1)))
    chunk = ev.db.scalar(
        "SELECT min(c.id) FROM chunks c JOIN documents d ON d.id = c.document_id "
        "WHERE c.chunker = %s AND d.source_url = %s",
        (strategy, step(1)["source_url"]),
    )
    ev.db.conn.execute("UPDATE chunks SET text = 'Text of an older version.' WHERE id = %s", (chunk,))

    run = ev.evaluate_fatal()

    assert_names(run, (r"\brechunk\b", rf"{strategy}|{re.escape(step(1)['source_url'])}"))


# -- AC-004-09: models ------------------------------------------------------------------------------------------
@pytest.mark.integration
@pytest.mark.parametrize("when", ["fails_to_load", "fails_to_run"])
@pytest.mark.parametrize("stage", [EMBEDDING, RERANKING])
def test_ac_004_09_model_failure_is_fatal(ev: EvalEnv, stage: str, when: str) -> None:
    """AC-004-09: either model failing to load or to run → fatal, model and stage named."""
    add_ladder(ev)
    ev.ready(make_item("first", step(1)))
    setattr(ev.models, when, {stage})

    run = ev.evaluate_fatal()

    assert MODEL_NAMES[stage] in run.output, run.describe()
    assert stage in run.output.lower(), run.describe()
    assert_no_question(run.output)


@pytest.mark.integration
@pytest.mark.parametrize("stage", [EMBEDDING, RERANKING])
def test_ac_004_09_model_failure_on_the_last_question_is_fatal(ev: EvalEnv, stage: str) -> None:
    """AC-004-09: a failure on any question, here the last one, gives no partial report. The error names the item by
    its id and does not repeat the question."""
    add_ladder(ev)
    items = [make_item(f"item-{r}", step(r)) for r in (1, 2, 3)]
    ev.ready(*items)
    working: ModelDoubles = ev.models
    ev.models = FailsOnQuestion(preferred=working.preferred, stage=stage, question=items[-1]["question"])

    run = ev.evaluate_fatal()

    assert ev.models.queries, "the questions before it were searched"
    assert MODEL_NAMES[stage] in run.output and stage in run.output.lower(), run.describe()
    assert_names(run, (r"\bitem-3\b",))
    assert_no_question(run.output)


# -- AC-004-09: thresholds and manifest -------------------------------------------------------------------------
@pytest.mark.parametrize(
    ("text", "named"),
    [
        pytest.param(None, (), id="missing"),
        pytest.param("[significance\nlevel = 0.05\n", (), id="invalid TOML"),
        pytest.param("", (r"level|significance",), id="empty"),
        pytest.param("[significance]\n", (r"level",), id="no level"),
        pytest.param('[significance]\nlevel = "low"\n', (r"level",), id="level of the wrong type"),
        pytest.param("[significance]\nlevel = 0\n", (r"level",), id="level 0"),
        pytest.param("[significance]\nlevel = 1.5\n", (r"level",), id="level over 1"),
        pytest.param(
            "[significance]\nlevel = 0.05\n[retrieval.fixed_words]\nrecall_at_10 = 1.2\n",
            (r"recall_at_10",),
            id="threshold over 1",
        ),
        pytest.param(
            "[significance]\nlevel = 0.05\n[retrieval.fixed_words]\nrecal_at_10 = 0.5\n",
            (r"recal_at_10",),
            id="unknown key",
        ),
    ],
)
def test_ac_004_09_unusable_thresholds_are_fatal(
    offline_eval: EvalEnv, text: str | None, named: tuple[str, ...]
) -> None:
    """AC-004-09: `eval/thresholds.toml` missing, malformed or without a significance level → fatal, file and problem
    named, before the database and the models. A misspelled threshold is not read as "none is set"."""
    offline_eval.write_valid_inputs()
    if text is None:
        offline_eval.thresholds_path.unlink()
    else:
        offline_eval.write_thresholds_text(text)
    connection = offline_eval.unreachable_database()

    run = offline_eval.evaluate_fatal()

    assert_names(run, (r"thresholds\.toml", *named))
    assert_stopped_before_database_and_models(offline_eval, run, connection)


@pytest.mark.parametrize(
    ("content", "named"),
    [
        pytest.param(None, (r"manifest\.jsonl", r"build-manifest"), id="missing"),
        pytest.param(b"{not json\n", (r"manifest", r"line\W*1\b"), id="invalid JSON"),
        pytest.param(manifest_bytes([manifest_entry("not-a-url")]), (r"manifest", r"not-a-url"), id="invalid entry"),
    ],
)
def test_ac_004_09_unusable_manifest_is_fatal(
    offline_eval: EvalEnv, content: bytes | None, named: tuple[str, ...]
) -> None:
    """AC-004-09: a corpus manifest that is missing or malformed → fatal before the database and the models."""
    offline_eval.write_valid_inputs()
    if content is None:
        offline_eval.manifest_path.unlink()
    else:
        offline_eval.manifest_path.write_bytes(content)
    connection = offline_eval.unreachable_database()

    run = offline_eval.evaluate_fatal()

    assert_names(run, named)
    assert_stopped_before_database_and_models(offline_eval, run, connection)
