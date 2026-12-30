"""Migrations on an empty schema (AC-001-12) and an unreachable database."""

from __future__ import annotations

import socket

import psycopg
import pytest

from offshore_rag.config import Settings
from offshore_rag.db.connection import DatabaseUnavailable, connect
from offshore_rag.db.migrate import migrate, pending_migrations
from tests.conftest import PgSchema

pytestmark = pytest.mark.integration

ALL_MIGRATIONS = ["0001_corpus", "0002_chunk_section", "0003_retrieval"]


def test_migrate_creates_tables_and_is_idempotent(postgres: PgSchema) -> None:
    assert pending_migrations(postgres.conn) == ALL_MIGRATIONS
    applied = migrate(postgres.conn)
    assert applied == ALL_MIGRATIONS
    for table in ("documents", "pages", "chunks", "embedding_configs", "chunk_embeddings", "schema_migrations"):
        assert postgres.table_exists(table), table
    assert pending_migrations(postgres.conn) == []
    assert migrate(postgres.conn) == []
    assert postgres.scalar("SELECT count(*) FROM schema_migrations") == len(ALL_MIGRATIONS)


def test_checks_are_enforced(postgres: PgSchema) -> None:
    migrate(postgres.conn)
    insert = (
        "INSERT INTO documents (source_url, doc_type, listing_url, sha256, retrieved_at, raw_path, page_count, "
        "image_only) VALUES (%s, %s, 'l', %s, now(), 'p', %s, false)"
    )
    sha = "a" * 64
    with pytest.raises(psycopg.errors.CheckViolation):
        postgres.conn.execute(insert, ("u1", "bogus", sha, 1))
    with pytest.raises(psycopg.errors.CheckViolation):
        postgres.conn.execute(insert, ("u2", "safety_alert", sha, 0))
    postgres.conn.execute(insert, ("u3", "safety_alert", sha, 2))
    with pytest.raises(psycopg.errors.UniqueViolation):
        postgres.conn.execute(insert, ("u3", "panel_report", sha, 2))
    doc_id = postgres.scalar("SELECT id FROM documents WHERE source_url = 'u3'")
    with pytest.raises(psycopg.errors.CheckViolation):
        postgres.conn.execute(
            "INSERT INTO pages (document_id, page_number, text, image_only, char_count) VALUES (%s, 0, '', true, 0)",
            (doc_id,),
        )
    with pytest.raises(psycopg.errors.CheckViolation):
        postgres.conn.execute(
            "INSERT INTO chunks (document_id, chunker, chunker_params, ordinal, page_start, page_end, text, "
            "char_count, word_count) VALUES (%s, 'c', '{}', 0, 2, 1, 'x', 1, 1)",
            (doc_id,),
        )
    with pytest.raises(psycopg.errors.CheckViolation):
        postgres.conn.execute(
            "INSERT INTO chunks (document_id, chunker, chunker_params, ordinal, page_start, page_end, text, "
            "char_count, word_count) VALUES (%s, 'c', '{}', 0, 1, 1, '', 0, 0)",
            (doc_id,),
        )


def test_unreachable_database_raises_without_password() -> None:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    settings = Settings(database_url=f"postgresql://u:pa55w0rd-xyz@127.0.0.1:{port}/somedb", _env_file=None)  # type: ignore[arg-type]
    with pytest.raises(DatabaseUnavailable) as exc:
        connect(settings)
    msg = str(exc.value)
    assert "pa55w0rd-xyz" not in msg
    assert "127.0.0.1" in msg
    assert str(port) in msg
    assert "somedb" in msg


def test_missing_database_url_raises() -> None:
    with pytest.raises(DatabaseUnavailable, match="DATABASE_URL"):
        connect(Settings(_env_file=None))


_CHUNK_INSERT = (
    "INSERT INTO chunks (document_id, chunker, chunker_params, ordinal, page_start, page_end, text, "
    "char_count, word_count, section) VALUES (%s, 'c', '{}', %s, 1, 1, 'x', 1, 1, %s)"
)


def _document(postgres: PgSchema) -> int:
    postgres.conn.execute(
        "INSERT INTO documents (source_url, doc_type, listing_url, sha256, retrieved_at, raw_path, page_count, "
        "image_only) VALUES ('u', 'safety_alert', 'l', %s, now(), 'p', 1, false)",
        ("a" * 64,),
    )
    return int(postgres.scalar("SELECT id FROM documents WHERE source_url = 'u'"))


def test_ac_002_01_migration_0002_applies_on_clean_schema_and_on_0001(
    postgres: PgSchema, monkeypatch: pytest.MonkeyPatch
) -> None:
    """AC-002-01: 0002 applies from scratch and on a schema already at 0001."""
    from offshore_rag.db import migrate as m

    original = m._available()
    monkeypatch.setattr(m, "_available", lambda: {k: v for k, v in original.items() if k == "0001_corpus"})
    assert migrate(postgres.conn) == ["0001_corpus"]
    monkeypatch.setattr(m, "_available", lambda: {k: v for k, v in original.items() if k < "0003"})
    assert migrate(postgres.conn) == ["0002_chunk_section"]
    assert (
        postgres.scalar(
            "SELECT count(*) FROM information_schema.columns WHERE table_schema = current_schema() "
            "AND table_name = 'chunks' AND column_name = 'section'"
        )
        == 1
    )


def test_ac_002_01_empty_section_rejected_and_null_allowed(postgres: PgSchema) -> None:
    """AC-002-01: `section` is NULL (fixed_words) or non-empty (structure_aware); an empty label is rejected."""
    migrate(postgres.conn)
    doc_id = _document(postgres)
    postgres.conn.execute(_CHUNK_INSERT, (doc_id, 0, None))
    postgres.conn.execute(_CHUNK_INSERT, (doc_id, 1, "Findings"))
    with pytest.raises(psycopg.errors.CheckViolation):
        postgres.conn.execute(_CHUNK_INSERT, (doc_id, 2, ""))


_VECTOR_SCHEMA = (
    "SELECT n.nspname FROM pg_extension e JOIN pg_namespace n ON n.oid = e.extnamespace WHERE e.extname = 'vector'"
)


def test_ac_003_01_migration_0003_applies_on_0002_and_fills_the_search_vector_of_stored_chunks(
    postgres: PgSchema, monkeypatch: pytest.MonkeyPatch
) -> None:
    """AC-003-01, AC-003-07: stored chunks are indexed by the migration itself; their text does not change."""
    from offshore_rag.db import migrate as m

    with monkeypatch.context() as patch:
        available = m._available()
        patch.setattr(m, "_available", lambda: {k: v for k, v in available.items() if k < "0003"})
        migrate(postgres.conn)
    doc_id = _document(postgres)
    postgres.conn.execute(_CHUNK_INSERT, (doc_id, 0, None))
    postgres.conn.execute(
        "UPDATE chunks SET text = 'The slings parted.', section = 'Findings' WHERE document_id = %s", (doc_id,)
    )
    before = postgres.rows("SELECT id, text, page_start, page_end FROM chunks")

    assert migrate(postgres.conn) == ["0003_retrieval"]

    assert postgres.rows("SELECT id, text, page_start, page_end FROM chunks") == before
    matches = "SELECT count(*) FROM chunks WHERE search_vector @@ plainto_tsquery('english', %s)"
    assert postgres.scalar(matches, ("sling",)) == 1
    assert postgres.scalar(matches, ("finding",)) == 1
    assert (
        postgres.scalar(
            "SELECT count(*) FROM pg_indexes WHERE schemaname = current_schema() AND indexname = 'chunks_search_vector'"
        )
        == 1
    )


def test_ac_003_02_vector_extension_is_in_public_and_survives_the_schema(postgres: PgSchema) -> None:
    """AC-003-01, AC-003-02: dropping the schema that ran the migration leaves the extension for the others."""
    migrate(postgres.conn)
    assert postgres.scalar(_VECTOR_SCHEMA) == "public"
    postgres.conn.execute(f'DROP SCHEMA "{postgres.schema}" CASCADE')
    assert postgres.scalar(_VECTOR_SCHEMA) == "public"
    postgres.conn.execute(f'CREATE SCHEMA "{postgres.schema}"')  # the fixture drops it


@pytest.mark.parametrize(
    ("section", "expected"),
    [
        (None, "The slings parted."),
        ("17. FINDINGS", "17. FINDINGS The slings parted."),
        ("acronyms", "acronyms The slings parted."),
        ("preamble", "The slings parted."),
        ("alert", "The slings parted."),
        ("structure_not_recognized", "The slings parted."),
    ],
)
def test_ac_003_07_chunk_search_text_adds_real_labels_and_leaves_out_markers(
    postgres: PgSchema, section: str | None, expected: str
) -> None:
    """AC-003-07: the searchable text is the label and the text; chunker markers are not words of the report."""
    migrate(postgres.conn)
    assert postgres.scalar("SELECT chunk_search_text(%s, %s)", (section, "The slings parted.")) == expected


@pytest.mark.parametrize(
    ("body", "expected"),
    [
        ("the galley/diner area", "the galley diner area"),
        ("SLIP/TRIP/FALL", "SLIP TRIP FALL"),
        ("A worker fell.The deck", "A worker fell The deck"),
        ("and so on...then", "and so on then"),
        ("caída/écart", "caída écart"),
        ("a.m.The crew", "a.m The crew"),
        ("fell.A worker", "fell A worker"),
        ("3.Rosebud", "3 Rosebud"),
        ("REPRESENTATIVE /SUPERVISOR", "REPRESENTATIVE  SUPERVISOR"),
        # Single letters stay together: a loose letter matches unrelated chunks.
        ("the A/C unit", "the A/C unit"),
        ("at 5 p.m. he", "at 5 p.m. he"),
        ("U.S. Coast Guard", "U.S. Coast Guard"),
        ("Rosebud L.L.C.", "Rosebud L.L.C."),
        ("the M/V Rosebud", "the M/V Rosebud"),
        # Numbers, dates, codes and marks that join nothing: left as they are.
        ("3.5 psi", "3.5 psi"),
        ("5/8", "5/8"),
        ("10/30/2019", "10/30/2019"),
        ("H2S/15MIN", "H2S/15MIN"),
        ("The slings parted.", "The slings parted."),
        ("It fell. The deck / rack", "It fell. The deck / rack"),
    ],
)
def test_ac_003_05_split_joined_words_separates_only_words(postgres: PgSchema, body: str, expected: str) -> None:
    """AC-003-05, AC-003-08: words joined by "/" or "." are separated; abbreviations, numbers, dates and codes are not."""
    migrate(postgres.conn)
    assert postgres.scalar("SELECT split_joined_words(%s)", (body,)) == expected


def test_ac_003_02_deleting_a_chunk_deletes_its_embeddings(postgres: PgSchema) -> None:
    """AC-003-02: no embedding of a deleted chunk remains."""
    migrate(postgres.conn)
    doc_id = _document(postgres)
    postgres.conn.execute(_CHUNK_INSERT, (doc_id, 0, None))
    postgres.conn.execute(
        "INSERT INTO embedding_configs (model, revision, text_form, dimension) VALUES ('m', 'r', 't', 3)"
    )
    postgres.conn.execute(
        "INSERT INTO chunk_embeddings (chunk_id, config_id, embedding, truncated) "
        "SELECT c.id, e.id, '[1,0,0]'::public.vector, false FROM chunks c, embedding_configs e"
    )
    assert postgres.scalar("SELECT count(*) FROM chunk_embeddings") == 1
    postgres.conn.execute("DELETE FROM chunks")
    assert postgres.scalar("SELECT count(*) FROM chunk_embeddings") == 0
