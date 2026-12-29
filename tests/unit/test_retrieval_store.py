"""`RetrievalStore`: embedding configurations, missing chunks, coverage and what the summary lists (spec 003 T05)."""

from __future__ import annotations

from collections.abc import Iterator, Sequence
from dataclasses import replace

import psycopg
import pytest

from offshore_rag.retrieval.store import ChunkRef, Coverage, EmbeddingConfig, NewEmbedding, RetrievalStore
from tests.conftest import PgSchema, migrate_schema
from tests.support.models import ModelDoubles
from tests.support.retrieval import RetrievalEnv, Seed, doc_url
from tests.support.structure import FIXED, STRUCTURE

pytestmark = pytest.mark.integration

CONFIG = EmbeddingConfig(model="org/current", revision="c" * 40, text_form="label+text/1", dimension=2)
OTHER = replace(CONFIG, revision="d" * 40)


@pytest.fixture
def corpus(postgres: PgSchema, monkeypatch: pytest.MonkeyPatch) -> RetrievalEnv:
    migrate_schema(postgres)
    return RetrievalEnv(ModelDoubles(), monkeypatch, pg=postgres)


@pytest.fixture
def store(corpus: RetrievalEnv) -> Iterator[RetrievalStore]:
    with psycopg.connect(corpus.db.url, autocommit=True) as conn:
        yield RetrievalStore(conn)


def _embed(
    store: RetrievalStore, ids: Sequence[int], config: EmbeddingConfig = CONFIG, *, truncated: bool = False
) -> int:
    rows = [NewEmbedding(chunk_id, [0.6, 0.8], truncated) for chunk_id in ids]
    return store.save_embeddings(store.get_or_create_config(config), rows)


def test_a_configuration_is_created_once_and_found_again(store: RetrievalStore, corpus: RetrievalEnv) -> None:
    first = store.get_or_create_config(CONFIG)

    assert store.get_or_create_config(CONFIG) == first
    others = [replace(CONFIG, model="org/x"), OTHER, replace(CONFIG, text_form="text/1")]
    assert len({first, *(store.get_or_create_config(c) for c in others)}) == 4
    stored = corpus.db.rows(
        "SELECT model, revision, text_form, dimension FROM embedding_configs WHERE id = %s", (first,)
    )
    assert stored == [(CONFIG.model, CONFIG.revision, CONFIG.text_form, CONFIG.dimension)]
    assert corpus.db.scalar("SELECT count(*) FROM embedding_configs") == 4


def test_stored_strategies(store: RetrievalStore, corpus: RetrievalEnv) -> None:
    assert store.stored_strategies() == []
    corpus.add_document("a", ["one", "two"], chunker=STRUCTURE)
    corpus.add_document("a", ["one"])
    assert store.stored_strategies() == [FIXED, STRUCTURE]


def test_missing_chunks_are_those_of_the_strategy_and_configuration_shortest_first(
    store: RetrievalStore, corpus: RetrievalEnv
) -> None:
    long, short, labelled, marker, done = corpus.add_document(
        "a",
        [
            "a rather long chunk of text",
            "short",
            Seed("text", "17. FINDINGS"),  # the label counts for the length
            Seed("a marker", "preamble"),  # and a marker does not
            "x",
        ],
    )
    [other_strategy] = corpus.add_document("a", ["elsewhere"], chunker=STRUCTURE)
    config_id = store.get_or_create_config(CONFIG)
    _embed(store, [done])
    _embed(store, [long, short], OTHER)

    missing = store.missing_chunks(FIXED, config_id)

    assert [(c.id, c.search_text) for c in missing] == [
        (short, "short"),
        (marker, "a marker"),
        (labelled, "17. FINDINGS text"),
        (long, "a rather long chunk of text"),
    ]
    assert [c.id for c in store.missing_chunks(STRUCTURE, config_id)] == [other_strategy]


def test_saving_the_same_batch_twice_stores_it_once(store: RetrievalStore, corpus: RetrievalEnv) -> None:
    ids = corpus.add_document("a", ["one", "two"])

    assert _embed(store, ids) == 2
    assert _embed(store, ids, truncated=True) == 0

    assert corpus.embeddings() == {i: pytest.approx([0.6, 0.8]) for i in ids}
    assert corpus.db.rows("SELECT DISTINCT truncated FROM chunk_embeddings") == [(False,)]


def test_a_batch_is_stored_whole_or_not_at_all(store: RetrievalStore, corpus: RetrievalEnv) -> None:
    [chunk_id] = corpus.add_document("a", ["one"])

    with pytest.raises(psycopg.errors.ForeignKeyViolation):
        _embed(store, [chunk_id, chunk_id + 1000])

    assert corpus.embeddings() == {}


def test_ac_003_10_coverage_of_every_state(store: RetrievalStore, corpus: RetrievalEnv) -> None:
    """AC-003-10: the counts that tell apart each way in which a strategy cannot be searched in full."""
    assert store.coverage(FIXED, CONFIG) == Coverage(
        documents=0, chunks=0, missing_chunks=0, missing_documents=0, other_configs=()
    )

    a = corpus.add_document("a", ["one", "two"])
    b = corpus.add_document("b", ["three", "four"])
    c = corpus.add_document("c", ["five"])
    assert store.coverage(STRUCTURE, CONFIG) == Coverage(3, 0, 0, 0, ())  # no chunks of this strategy
    assert store.coverage(FIXED, CONFIG) == Coverage(3, 5, 5, 3, ())  # no embeddings
    store.get_or_create_config(OTHER)
    assert store.coverage(FIXED, CONFIG).other_configs == ()  # a configuration without embeddings does not count

    _embed(store, [*a, *b, *c], OTHER)
    assert store.coverage(FIXED, CONFIG) == Coverage(3, 5, 5, 3, (OTHER,))
    corpus.add_document("a", ["one"], chunker=STRUCTURE)
    assert store.coverage(STRUCTURE, CONFIG).other_configs == ()  # those embeddings are of the other strategy

    _embed(store, [*a, b[0]])
    assert store.coverage(FIXED, CONFIG) == Coverage(3, 5, 2, 2, (OTHER,))  # partial

    _embed(store, [b[1], *c])
    assert store.coverage(FIXED, CONFIG) == Coverage(3, 5, 0, 0, (OTHER,))  # complete


def test_ac_003_03_truncated_chunks_have_their_url_and_ordinal(store: RetrievalStore, corpus: RetrievalEnv) -> None:
    """AC-003-03: only those of the strategy and the configuration, by document and ordinal."""
    b = corpus.add_document("b", [Seed("x", ordinal=7), Seed("y", ordinal=3), "z"])
    a = corpus.add_document("a", [Seed("x", ordinal=5)])
    s = corpus.add_document("a", ["x"], chunker=STRUCTURE)
    _embed(store, [b[0], b[1], *a, *s], truncated=True)
    _embed(store, [b[2]])
    _embed(store, [b[2]], OTHER, truncated=True)
    config_id = store.get_or_create_config(CONFIG)

    assert store.truncated_chunks(FIXED, config_id) == [
        ChunkRef(doc_url("a"), 5),
        ChunkRef(doc_url("b"), 3),
        ChunkRef(doc_url("b"), 7),
    ]
    assert store.truncated_chunks(STRUCTURE, config_id) == [ChunkRef(doc_url("a"), 0)]


def test_ac_003_01_documents_without_chunks_of_a_strategy(store: RetrievalStore, corpus: RetrievalEnv) -> None:
    """AC-003-01: a document counts as missing for the strategy it has no chunk of, also when it has others."""
    corpus.add_document("scanned", [])
    corpus.add_document("both", ["x"])
    corpus.add_document("both", ["x"], chunker=STRUCTURE)
    corpus.add_document("fixed-only", ["x"])

    assert store.documents_without_chunks(FIXED) == [doc_url("scanned")]
    assert store.documents_without_chunks(STRUCTURE) == [doc_url("fixed-only"), doc_url("scanned")]
