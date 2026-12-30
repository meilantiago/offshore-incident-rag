"""`run_embed` and its summary (spec 003 T06)."""

from __future__ import annotations

from collections.abc import Iterator, Sequence
from dataclasses import dataclass, field

import psycopg
import pytest

from offshore_rag.ingestion.structural_report import NoChunksError
from offshore_rag.retrieval import models
from offshore_rag.retrieval.embed import EmbedError, EmbedSummary, StrategySummary, run_embed
from offshore_rag.retrieval.models import Embedded, EmbeddingModelSpec, ModelError
from offshore_rag.retrieval.store import ChunkRef, RetrievalStore
from tests.conftest import PgSchema, migrate_schema
from tests.support.models import ModelDoubles
from tests.support.retrieval import RetrievalEnv, Seed, doc_url
from tests.support.structure import FIXED, STRUCTURE

pytestmark = pytest.mark.integration


@pytest.fixture
def corpus(postgres: PgSchema, monkeypatch: pytest.MonkeyPatch) -> RetrievalEnv:
    migrate_schema(postgres)
    return RetrievalEnv(ModelDoubles(), monkeypatch, pg=postgres)


@pytest.fixture
def store(corpus: RetrievalEnv) -> Iterator[RetrievalStore]:
    with psycopg.connect(corpus.db.url, autocommit=True) as conn:
        yield RetrievalStore(conn)


@dataclass
class Embedder:
    """Marks as truncated the texts that contain LONG; fails at the batch number `fail_at`. `stored_before` holds how
    many embeddings another connection could see when each batch arrived."""

    corpus: RetrievalEnv
    fail_at: int | None = None
    loads: list[EmbeddingModelSpec] = field(default_factory=list)
    batches: list[list[str]] = field(default_factory=list)
    stored_before: list[int] = field(default_factory=list)

    def load(self, spec: EmbeddingModelSpec) -> Embedder:
        self.loads.append(spec)
        return self

    def embed_passages(self, texts: Sequence[str]) -> list[Embedded]:
        self.batches.append(list(texts))
        self.stored_before.append(len(self.corpus.embeddings()))
        if self.fail_at == len(self.batches):
            raise ModelError(model="org/m", stage="embedding", reason="out of memory")
        return [Embedded(vector=[0.6, 0.8], truncated="LONG" in t) for t in texts]

    def embed_query(self, text: str) -> Embedded:
        raise AssertionError("the build embeds no query")


def _fail_load(spec: EmbeddingModelSpec) -> Embedder:
    raise AssertionError("the model must not be loaded")


def test_batches_of_32_each_in_its_own_transaction(store: RetrievalStore, corpus: RetrievalEnv) -> None:
    corpus.add_document("a", [f"finding {i:02}" for i in range(70)])
    embedder = Embedder(corpus)

    run_embed(store, [FIXED], embedder.load)

    assert [len(b) for b in embedder.batches] == [32, 32, 6]
    assert embedder.stored_before == [0, 32, 64], "each batch is committed before the next one is embedded"
    assert embedder.loads == [models.EMBEDDING_MODEL]
    config = corpus.db.rows("SELECT model, revision, text_form, dimension FROM embedding_configs")
    spec = models.EMBEDDING_MODEL
    assert config == [(spec.model, spec.revision, models.TEXT_FORM, spec.dimension)]


def test_ac_003_02_the_model_is_not_loaded_when_nothing_is_missing(store: RetrievalStore, corpus: RetrievalEnv) -> None:
    """AC-003-02: a complete corpus needs no model."""
    corpus.add_document("a", ["one", "two"])
    run_embed(store, None, Embedder(corpus).load)

    summary = run_embed(store, None, _fail_load)

    [item] = summary.strategies
    assert (item.strategy, item.embedded, item.already_embedded) == (FIXED, 0, 2)


def test_ac_003_11_a_failure_in_the_third_batch_keeps_the_first_two(
    store: RetrievalStore, corpus: RetrievalEnv
) -> None:
    """AC-003-11: the error carries the cause and the chunks left, of every requested strategy."""
    corpus.add_document("a", [f"finding {i:02}" for i in range(70)])
    corpus.add_document("a", ["one", "two"], chunker=STRUCTURE)

    with pytest.raises(EmbedError) as caught:
        run_embed(store, None, Embedder(corpus, fail_at=3).load)

    assert len(corpus.embeddings()) == 64
    assert caught.value.chunks_left == 8
    for part in ("org/m", "embedding", "out of memory", "8 chunk(s)"):
        assert part in str(caught.value)
    resumed = run_embed(store, None, Embedder(corpus).load)
    assert [(s.strategy, s.embedded, s.already_embedded) for s in resumed.strategies] == [
        (FIXED, 6, 64),
        (STRUCTURE, 2, 0),
    ]


def test_ac_003_11_a_model_that_does_not_load_leaves_every_chunk(store: RetrievalStore, corpus: RetrievalEnv) -> None:
    """AC-003-11: loading fails after the missing chunks are known, so they are counted."""
    corpus.add_document("a", ["one", "two", "three"])

    def load(spec: EmbeddingModelSpec) -> Embedder:
        raise ModelError(model=spec.model, stage="embedding", reason="files are missing")

    with pytest.raises(EmbedError) as caught:
        run_embed(store, [FIXED], load)

    assert caught.value.chunks_left == 3
    assert "files are missing" in str(caught.value)


def test_ac_003_10_a_strategy_without_chunks_fails_before_anything_is_built(
    store: RetrievalStore, corpus: RetrievalEnv
) -> None:
    """AC-003-10: no model is loaded and nothing is stored, not even for the strategy that has chunks."""
    with pytest.raises(NoChunksError, match="no chunks stored in the database"):
        run_embed(store, None, _fail_load)
    with pytest.raises(NoChunksError, match=FIXED):  # a requested strategy is named, also on an empty corpus
        run_embed(store, [FIXED], _fail_load)
    corpus.add_document("a", ["one"])

    with pytest.raises(NoChunksError, match=STRUCTURE):
        run_embed(store, [FIXED, STRUCTURE], _fail_load)

    assert corpus.embeddings() == {}
    assert corpus.db.scalar("SELECT count(*) FROM embedding_configs") == 0


def test_only_the_requested_strategies_are_built_each_once(store: RetrievalStore, corpus: RetrievalEnv) -> None:
    corpus.add_document("a", ["one"])
    ids = corpus.add_document("a", ["one", "two"], chunker=STRUCTURE)

    summary = run_embed(store, [STRUCTURE, STRUCTURE], Embedder(corpus).load)

    assert [s.strategy for s in summary.strategies] == [STRUCTURE]
    assert set(corpus.embeddings()) == set(ids)


def test_ac_003_03_the_summary_comes_from_the_database(store: RetrievalStore, corpus: RetrievalEnv) -> None:
    """AC-003-01, AC-003-03: chunks over the limit and documents without chunks are also listed by a later run."""
    corpus.add_document("scanned", [])
    corpus.add_document("a", ["one", Seed("LONG text", ordinal=4)])
    corpus.add_document("b", [Seed("one", "LONG title", ordinal=9)], chunker=STRUCTURE)
    run_embed(store, None, Embedder(corpus).load)

    summary = run_embed(store, None, _fail_load)

    fixed, structure = summary.strategies
    assert fixed.truncated == [ChunkRef(doc_url("a"), 4)]
    assert fixed.documents_without_chunks == [doc_url("b"), doc_url("scanned")]
    assert structure.truncated == [ChunkRef(doc_url("b"), 9)]
    assert structure.documents_without_chunks == [doc_url("a"), doc_url("scanned")]


def test_durations_are_per_strategy_and_the_total_includes_loading_the_model(
    store: RetrievalStore, corpus: RetrievalEnv
) -> None:
    corpus.add_document("a", ["one"])
    corpus.add_document("a", ["one"], chunker=STRUCTURE)
    now = 0.0
    embedder = Embedder(corpus)

    def clock() -> float:
        return now

    def load(spec: EmbeddingModelSpec) -> Embedder:
        nonlocal now
        now += 10.0
        return embedder.load(spec)

    embed_passages = embedder.embed_passages

    def slow(texts: Sequence[str]) -> list[Embedded]:
        nonlocal now
        now += 1.0 if not embedder.batches else 2.0
        return embed_passages(texts)

    corpus.monkeypatch.setattr(embedder, "embed_passages", slow)

    summary = run_embed(store, None, load, clock)

    assert [s.seconds for s in summary.strategies] == [1.0, 2.0]
    assert summary.total_seconds == 13.0


def test_ac_003_01_each_figure_of_the_text_has_its_label() -> None:
    """AC-003-01, AC-003-03: which number is which, since the acceptance tests only look for the numbers."""
    summary = EmbedSummary(
        model="org/m",
        revision="abc",
        text_form="label+text/1",
        strategies=[
            StrategySummary(FIXED, 5, 7, [ChunkRef("https://x.test/a.pdf", 41)], ["https://x.test/b.pdf"], 1.26),
            StrategySummary(STRUCTURE, 0, 3, [], [], 0.0),
        ],
        total_seconds=12.34,
    )

    assert summary.format().splitlines() == [
        "Embedding summary",
        "Model: org/m (revision abc, text form label+text/1)",
        "fixed_words",
        "  chunks embedded: 5",
        "  chunks that already had an embedding: 7",
        "  chunks over the input limit, embedded from the part that fits: 1",
        "    ordinal 41 of https://x.test/a.pdf",
        "  documents without chunks, which search cannot find: 1",
        "    https://x.test/b.pdf",
        "  duration: 1.3 s",
        "structure_aware",
        "  chunks embedded: 0",
        "  chunks that already had an embedding: 3",
        "  chunks over the input limit, embedded from the part that fits: 0",
        "  documents without chunks, which search cannot find: 0",
        "  duration: 0.0 s",
        "Total duration, with the model loading: 12.3 s",
    ]
