"""`RetrievalStore`: embedding configurations, missing chunks, coverage and what the summary lists (spec 003 T05); the
lexical and semantic rankings and the chunks of a result (T08)."""

from __future__ import annotations

from collections.abc import Iterator, Sequence
from dataclasses import replace

import psycopg
import pytest

from offshore_rag.retrieval.store import (
    ChunkRef,
    Coverage,
    EmbeddingConfig,
    NewEmbedding,
    RetrievalStore,
    StoredChunk,
)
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


# -- lexical ranking (T08) ----------------------------------------------------------------------------------------
def test_ac_003_05_a_chunk_that_shares_one_word_with_the_question_matches(
    store: RetrievalStore, corpus: RetrievalEnv
) -> None:
    """AC-003-05: any word is enough, more shared words rank higher, and a chunk that shares none is absent."""
    one, none, three, two = corpus.add_document(
        "a",
        [
            "The crane was idle.",
            "Nothing to see here.",
            "The crane dropped the load on a worker.",
            "A crane with a load.",
        ],
    )

    ranking = store.lexical_ranking("Why did the crane drop its load on the worker?", FIXED, 10)

    assert ranking == [three, two, one]
    assert none not in ranking


@pytest.mark.parametrize(
    "query",
    [
        "crane & ! | <-> :* ( )",
        "crane'; DROP TABLE chunks; --",
        "'crane' \"boom OR",
        "the of and crane",
        "crane\\ %s %(x)s $1",
        "!crane",
    ],
)
def test_operators_quotes_and_stop_words_in_the_query_are_harmless(
    store: RetrievalStore, corpus: RetrievalEnv, query: str
) -> None:
    [crane, _] = corpus.add_document("a", ["The crane failed.", "The hose burst."])

    assert store.lexical_ranking(query, FIXED, 10) == [crane]


@pytest.mark.parametrize("query", ["the of and", "?!", "volcano"])
def test_a_query_without_a_known_word_matches_nothing(store: RetrievalStore, corpus: RetrievalEnv, query: str) -> None:
    corpus.add_document("a", ["The crane of the platform and the hose."])

    assert store.lexical_ranking(query, FIXED, 10) == []


def test_ac_003_07_a_term_only_in_the_label_matches(store: RetrievalStore, corpus: RetrievalEnv) -> None:
    """AC-003-07: the label is searchable, and a marker label is not."""
    labelled, _ = corpus.add_document("a", [Seed("Poor housekeeping.", "19. CAUSES"), Seed("Deck.", "preamble")])

    assert store.lexical_ranking("cause", FIXED, 10) == [labelled]
    assert store.lexical_ranking("preamble", FIXED, 10) == []


@pytest.mark.parametrize("query", ["trip", "fall", "trip/fall", "fall.trip"])
def test_ac_003_05_joined_words_match_in_the_text_the_label_and_the_query(
    store: RetrievalStore, corpus: RetrievalEnv, query: str
) -> None:
    """AC-003-05: words joined by "/" or "." match as separate words; the texts read back keep them joined."""
    ids = corpus.add_document(
        "a", ["SLIP/TRIP/FALL", "A trip.Fall protection.", Seed("Yes.", "9. TRIP/FALL"), "Trip and fall."]
    )
    corpus.add_document("b", ["A strip/fallow."])

    assert sorted(store.lexical_ranking(query, FIXED, 10)) == ids
    assert store.chunks(ids[:1])[0].search_text == "SLIP/TRIP/FALL"


@pytest.mark.parametrize("query", ["A/C", "p.m.", "U.S."])
def test_ac_003_05_an_abbreviation_matches_whole_and_not_a_loose_letter(
    store: RetrievalStore, corpus: RetrievalEnv, query: str
) -> None:
    """AC-003-05: in the text and in the label."""
    ids = corpus.add_document("a", [f"The {query} entry.", Seed("Yes.", f"9. {query}")])
    corpus.add_document("b", ["Items a, c, m, p, s and u."])

    assert sorted(store.lexical_ranking(query, FIXED, 10)) == ids


def test_numbers_joined_by_a_slash_or_a_period_still_match_whole(store: RetrievalStore, corpus: RetrievalEnv) -> None:
    decimal, fraction, _ = corpus.add_document("a", ["At 3.5 psi.", "A 5/8 inch line.", "Items 3, 5 and 8."])

    assert store.lexical_ranking("3.5", FIXED, 10) == [decimal]
    assert fraction in store.lexical_ranking("5/8", FIXED, 10)


def test_the_lexical_ranking_keeps_to_one_strategy_breaks_ties_by_id_and_is_cut(
    store: RetrievalStore, corpus: RetrievalEnv
) -> None:
    corpus.add_document("a", ["The crane failed."], chunker=STRUCTURE)
    ids = corpus.add_document("a", ["The crane failed."] * 5)
    corpus.db.conn.execute("UPDATE chunks SET ordinal = ordinal WHERE id = %s", (ids[0],))  # moves the row

    assert store.lexical_ranking("crane", FIXED, 10) == ids
    assert store.lexical_ranking("crane", FIXED, 3) == ids[:3]


# -- semantic ranking (T08) ---------------------------------------------------------------------------------------
def _embed_as(store: RetrievalStore, vectors: dict[int, list[float]], config: EmbeddingConfig = CONFIG) -> None:
    rows = [NewEmbedding(chunk_id, vector, False) for chunk_id, vector in vectors.items()]
    store.save_embeddings(store.get_or_create_config(config), rows)


def test_the_semantic_ranking_is_by_cosine_distance(store: RetrievalStore, corpus: RetrievalEnv) -> None:
    """The length of a vector does not count: by Euclidean distance or inner product the order would be another."""
    far, near, middle = corpus.add_document("a", ["one", "two", "three"])
    _embed_as(store, {far: [0.0, 1.0], near: [0.1, 0.0], middle: [5.0, 5.0]})

    assert store.semantic_ranking([1.0, 0.0], FIXED, CONFIG, 10) == [near, middle, far]


def test_the_semantic_ranking_keeps_to_one_strategy_and_configuration(
    store: RetrievalStore, corpus: RetrievalEnv
) -> None:
    current, older, _missing = corpus.add_document("a", ["one", "two", "three"])
    other_strategy = corpus.add_document("a", ["one"], chunker=STRUCTURE)
    _embed_as(store, {current: [0.0, 1.0], other_strategy[0]: [1.0, 0.0]})
    three_dimensions = replace(OTHER, dimension=3)  # vectors of another configuration may not even be comparable
    _embed_as(store, {older: [1.0, 0.0, 0.0]}, three_dimensions)

    assert store.semantic_ranking([1.0, 0.0], FIXED, CONFIG, 10) == [current]
    assert store.semantic_ranking([1.0, 0.0], FIXED, replace(CONFIG, model="org/unknown"), 10) == []


def test_the_semantic_ranking_breaks_ties_by_id_and_is_cut(store: RetrievalStore, corpus: RetrievalEnv) -> None:
    ids = corpus.add_document("a", ["same"] * 5)
    _embed_as(store, {i: [0.6, 0.8] for i in reversed(ids)})

    assert store.semantic_ranking([1.0, 0.0], FIXED, CONFIG, 10) == ids
    assert store.semantic_ranking([1.0, 0.0], FIXED, CONFIG, 3) == ids[:3]


# -- reading the results (T08) ------------------------------------------------------------------------------------
def test_ac_003_07_chunks_come_in_the_requested_order_with_both_texts(
    store: RetrievalStore, corpus: RetrievalEnv
) -> None:
    """AC-003-07: the text as stored, and apart from it the searchable text with the label."""
    [plain] = corpus.add_document("a", [Seed("Text  “as”\n stored.", pages=(2, 3))], doc_type="panel_report")
    [labelled] = corpus.add_document("b", [Seed("Text.", "17. FINDINGS")], chunker=STRUCTURE)

    assert store.chunks([labelled, plain]) == [
        StoredChunk(
            labelled, doc_url("b"), "district_report", 1, 1, STRUCTURE, "17. FINDINGS", "Text.", "17. FINDINGS Text."
        ),
        StoredChunk(
            plain, doc_url("a"), "panel_report", 2, 3, FIXED, None, "Text  “as”\n stored.", "Text  “as”\n stored."
        ),
    ]
    assert store.chunks([]) == []


def test_a_snapshot_does_not_see_what_another_connection_changes(store: RetrievalStore, corpus: RetrievalEnv) -> None:
    """An `ingest` in the middle of a search cannot mix old and new chunks in one result."""
    [old] = corpus.add_document("a", ["The crane failed."])

    with store.snapshot():
        assert store.coverage(FIXED, CONFIG).chunks == 1
        corpus.db.conn.execute("DELETE FROM chunks")
        corpus.add_document("a", ["The crane was repaired.", "The crane was moved."])
        assert store.lexical_ranking("crane", FIXED, 10) == [old]
        assert [c.text for c in store.chunks([old])] == ["The crane failed."]

    assert len(store.lexical_ranking("crane", FIXED, 10)) == 2
