"""AC-003-01, AC-003-02, AC-003-03: `offshore-rag embed` builds one embedding per chunk, only where one is missing."""

from __future__ import annotations

import re

import pytest

from tests.support import pdfs
from tests.support.ingest import EXIT_OK, EXIT_PARTIAL, REAL_ALERT_PDF, assert_exit
from tests.support.models import DIMENSION, EMBED_MODEL, EMBED_REVISION, concept_vector
from tests.support.retrieval import (
    RetrievalEnv,
    Seed,
    doc_url,
    found_by,
    numbers,
    searchable_text,
    strategy_block,
)
from tests.support.structure import ALERT, COMMITTED, DISTRICT, FIXED, NO_REMOVAL, STRUCTURE, Doc, serve_docs
from tests.support.structure import set_strategies as set_chunkers

pytestmark = pytest.mark.integration

SCANNED = Doc("scanned-report", "district_report", pdfs.image_only_pdf, NO_REMOVAL)


# -- AC-003-01 --------------------------------------------------------------------------------------------------
def test_ac_003_01_every_chunk_of_both_strategies_gets_one_embedding(pipeline: RetrievalEnv) -> None:
    """AC-003-01: one embedding per chunk, of that chunk, recorded with its configuration; chunks do not change."""
    serve_docs(pipeline.bsee, COMMITTED)
    set_chunkers(pipeline.bsee, [FIXED, STRUCTURE])
    assert_exit(pipeline.run("ingest"), EXIT_OK)
    chunks = pipeline.chunk_rows()
    assert {row[2] for row in chunks} == {FIXED, STRUCTURE}

    assert_exit(pipeline.embed(FIXED, STRUCTURE), EXIT_OK)

    assert pipeline.chunk_rows() == chunks, "chunk ids, text and page ranges must not change"
    stored = pipeline.embeddings()
    assert set(stored) == {row[0] for row in chunks}
    expected = {row[0]: concept_vector(searchable_text(row[7], row[6])) for row in chunks}
    assert len({tuple(v) for v in expected.values()}) > 5, "the fixtures must give different vectors"
    for chunk_id, vector in expected.items():
        assert stored[chunk_id] == pytest.approx(vector, abs=1e-5), f"chunk {chunk_id} has the embedding of another"

    [(model, revision, text_form, dimension)] = pipeline.db.rows(
        "SELECT DISTINCT c.model, c.revision, c.text_form, c.dimension "
        "FROM chunk_embeddings e JOIN embedding_configs c ON c.id = e.config_id"
    )
    assert (model, revision, dimension) == (EMBED_MODEL, EMBED_REVISION, DIMENSION)
    assert text_form, "the configuration records which text was embedded"


def test_ac_003_01_summary_per_strategy(pipeline: RetrievalEnv) -> None:
    """AC-003-01: per strategy, chunks embedded, chunks that already had an embedding, documents with no chunk and
    the duration."""
    urls = {doc.name: url for url, doc in serve_docs(pipeline.bsee, [*COMMITTED, SCANNED]).items()}
    set_chunkers(pipeline.bsee, [FIXED, STRUCTURE])
    assert_exit(pipeline.run("ingest"), EXIT_OK)
    totals = dict(pipeline.db.rows("SELECT chunker, count(*) FROM chunks GROUP BY 1"))
    assert_exit(pipeline.embed(FIXED), EXIT_OK)

    run = pipeline.embed()  # without a strategy: every strategy with stored chunks

    assert_exit(run, EXIT_OK)
    assert len(pipeline.models.passages) == totals[STRUCTURE], "only structure_aware lacked embeddings"
    for strategy, total in totals.items():
        block = strategy_block(run.stdout, strategy)
        assert {total, 0} <= set(numbers(block)), f"{strategy}: {total} and 0 chunks expected:\n{block}"
        assert urls[SCANNED.name] in block, f"{strategy}: the image-only document is not listed:\n{block}"
        for doc in COMMITTED:
            assert urls[doc.name] not in block, f"{strategy}: {doc.name} does have chunks:\n{block}"
        assert re.search(r"\d\s*(ms|s|sec|seconds|min)\b", block), f"{strategy}: no duration:\n{block}"


# -- AC-003-02 --------------------------------------------------------------------------------------------------
def test_ac_003_02_second_build_computes_nothing(env: RetrievalEnv) -> None:
    """AC-003-02: with complete embeddings, a new build computes none and the stored ones stay the same."""
    env.add_document("a", ["The crane boom failed.", "Two workers were injured.", "A valve leaked gas."])
    env.add_document("a", [Seed("The crane boom failed.", "17. INVESTIGATION FINDINGS")], chunker=STRUCTURE)
    assert_exit(env.embed(), EXIT_OK)
    assert len(env.models.passages) == 4
    before = env.embeddings()

    run = env.embed()

    assert_exit(run, EXIT_OK)
    assert env.models.loaded == [] and env.models.passages == [], "nothing is missing, so no model is needed"
    assert env.embeddings() == before
    assert {3, 0} <= set(numbers(strategy_block(run.stdout, FIXED))), run.stdout
    assert {1, 0} <= set(numbers(strategy_block(run.stdout, STRUCTURE))), run.stdout


def test_ac_003_02_replaced_document_embeds_only_its_new_chunks(pipeline: RetrievalEnv) -> None:
    """AC-003-02: after a document is replaced, only its new chunks are embedded, no embedding of a deleted chunk
    remains and the old text is never returned."""
    path = "/sites/bsee.gov/files/changing.pdf"
    url = pipeline.bsee.serve_pdf(path, pdfs.text_pdf(3, tag="EDITIONALPHA"))
    stable = pipeline.bsee.serve_pdf("/sites/bsee.gov/files/469.pdf", REAL_ALERT_PDF.read_bytes())
    pipeline.bsee.write_manifest([pipeline.bsee.entry(path), pipeline.bsee.entry("/sites/bsee.gov/files/469.pdf")])
    assert_exit(pipeline.run("ingest"), EXIT_OK)
    assert_exit(pipeline.embed(), EXIT_OK)
    old = pipeline.chunk_ids(url)
    first = pipeline.search_json("editionalpha")
    assert any("lexical" in by for chunk_id, by in found_by(first).items() if chunk_id in old)

    pipeline.bsee.server.set_body(path, pdfs.text_pdf(5, tag="EDITIONBRAVO"))
    assert_exit(pipeline.run("ingest"), EXIT_OK)

    new = pipeline.chunk_ids(url)
    assert new and not new & old
    assert set(pipeline.embeddings()) == pipeline.chunk_ids(stable), "embeddings of deleted chunks must be gone"
    before_build = pipeline.search_json("editionalpha", code=EXIT_PARTIAL)
    run = pipeline.embed()
    assert_exit(run, EXIT_OK)
    assert sorted(pipeline.models.passages) == pipeline.searchable_texts(new), "only the new chunks are embedded"
    assert {len(new), len(pipeline.chunk_ids(stable))} <= set(numbers(strategy_block(run.stdout, FIXED))), run.stdout
    assert set(pipeline.embeddings()) == pipeline.chunk_ids()
    for payload in (before_build, pipeline.search_json("editionalpha")):
        assert payload["results"]
        assert all("EDITIONALPHA" not in r["text"] for r in payload["results"])
        assert all("lexical" not in r["found_by"] for r in payload["results"]), "the old text is still indexed"
    assert any("EDITIONBRAVO" in r["text"] for r in pipeline.search_json("editionbravo")["results"])


def test_ac_003_02_rebuilt_chunk_set_embeds_only_its_new_chunks(pipeline: RetrievalEnv) -> None:
    """AC-003-02: after `rechunk` rebuilds a set made by older rules, only the new chunks are embedded, no embedding of
    a deleted chunk remains and the old text is never returned."""
    urls = {doc.name: url for url, doc in serve_docs(pipeline.bsee, [DISTRICT, ALERT]).items()}
    assert_exit(pipeline.run("ingest"), EXIT_OK)
    old = pipeline.chunk_ids(urls[DISTRICT.name])
    pipeline.db.conn.execute(  # as if this set came from an older version of the chunker
        "UPDATE chunks SET chunker_params = '{\"rules\": \"older\"}', text = text || ' obsoletewording' "
        "WHERE id = ANY(%s)",
        (list(old),),
    )
    assert_exit(pipeline.embed(), EXIT_OK)
    assert set(pipeline.embeddings()) == pipeline.chunk_ids()

    assert_exit(pipeline.run("rechunk"), EXIT_OK)
    new = pipeline.chunk_ids(urls[DISTRICT.name])
    assert new and not new & old, "rechunk must have rebuilt the set"
    assert set(pipeline.embeddings()) == pipeline.chunk_ids(urls[ALERT.name])

    assert_exit(pipeline.embed(), EXIT_OK)

    assert sorted(pipeline.models.passages) == pipeline.searchable_texts(new)
    assert set(pipeline.embeddings()) == pipeline.chunk_ids()
    payload = pipeline.search_json("obsoletewording")
    assert payload["results"]
    assert all("obsoletewording" not in r["text"] and "lexical" not in r["found_by"] for r in payload["results"])


def test_ac_003_02_build_resumes_after_an_interruption(env: RetrievalEnv) -> None:
    """AC-003-02: after an interrupted build, the next one computes only the missing embeddings."""
    ids = env.add_document("long-report", [f"Finding {i}: the crane was inspected." for i in range(70)])
    env.models.stop_after_batches = 1
    env.models.stop_with = KeyboardInterrupt
    interrupted = env.embed()
    assert interrupted.exit_code != EXIT_OK, interrupted.describe()
    kept = env.embeddings()
    assert 0 < len(kept) < len(ids), "the finished batch is stored and the rest is not"

    env.models.stop_after_batches = None
    assert_exit(env.embed(), EXIT_OK)

    assert sorted(env.models.passages) == env.searchable_texts(set(ids) - set(kept))
    assert set(env.embeddings()) == set(ids)


def test_ac_003_02_ingest_and_rechunk_load_no_model(pipeline: RetrievalEnv) -> None:
    """AC-003-02: `ingest` and `rechunk` work without models and build no embeddings."""
    serve_docs(pipeline.bsee, [DISTRICT, ALERT])
    pipeline.models.fails_to_load = {"embedding", "reranking"}
    for command, chunkers in (("ingest", [FIXED]), ("rechunk", [FIXED, STRUCTURE])):
        set_chunkers(pipeline.bsee, chunkers)

        assert_exit(pipeline.run(command), EXIT_OK)

        assert pipeline.models.loaded == [], f"{command} loaded a model"
        assert {r[0] for r in pipeline.db.rows("SELECT DISTINCT chunker FROM chunks")} == set(chunkers)
        assert pipeline.embeddings() == {}, f"{command} built embeddings"


# -- AC-003-03 --------------------------------------------------------------------------------------------------
SHORT = "The crew inspected the crane."
LONG = " ".join(f"word{i}" for i in range(30))  # over the limit of 20 words given to the double


def test_ac_003_03_chunks_over_the_input_limit_are_embedded_and_listed(env: RetrievalEnv) -> None:
    """AC-003-03: chunks over the model's limit get an embedding, and the summary counts them per strategy and lists
    each one with its source URL and ordinal, also when nothing is left to build."""
    env.models.input_limit = 20
    env.add_document("fixed-a", [Seed(SHORT), Seed(LONG, ordinal=41), Seed(LONG, ordinal=43)])
    env.add_document("fixed-b", [Seed(SHORT), Seed(LONG, ordinal=47), Seed(SHORT, ordinal=48)])
    env.add_document("fixed-c", [Seed(SHORT, ordinal=49)])
    env.add_document(
        "fixed-a",
        [Seed(SHORT, "acronyms"), Seed(LONG, "17. FINDINGS", ordinal=57), Seed(LONG, "18. CAUSES", ordinal=59)],
        chunker=STRUCTURE,
    )
    truncated = {FIXED: {41, 43, 47}, STRUCTURE: {57, 59}}
    documents = {FIXED: {"fixed-a", "fixed-b"}, STRUCTURE: {"fixed-a"}}

    first = env.embed()
    received = list(env.models.passages)
    second = env.embed()

    assert len(received) == 10 and env.models.passages == []
    assert set(env.embeddings()) == env.chunk_ids(), "a chunk over the limit is embedded too"
    marked = env.db.rows("SELECT c.ordinal FROM chunk_embeddings e JOIN chunks c ON c.id = e.chunk_id WHERE truncated")
    assert {r[0] for r in marked} == truncated[FIXED] | truncated[STRUCTURE]
    for run in (first, second):
        assert_exit(run, EXIT_OK)
        for strategy, ordinals in truncated.items():
            block = strategy_block(run.stdout, strategy)
            found = set(numbers(block))
            assert len(ordinals) in found, f"{strategy}: number of chunks over the limit:\n{block}"
            assert ordinals <= found, f"{strategy}: ordinals of the chunks over the limit:\n{block}"
            assert not found & {48, 49}, f"{strategy}: chunks within the limit are listed:\n{block}"
            for name in documents[strategy]:
                assert doc_url(name) in block, f"{strategy}: {name} is not listed:\n{block}"
