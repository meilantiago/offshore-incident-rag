"""Fixtures for the hybrid retrieval acceptance tests (spec 003). Helpers are in tests/support/retrieval.py."""

from __future__ import annotations

from pathlib import Path

import pytest

from tests.conftest import PgSchema, migrate_schema

# The fake bsee.gov, its operator environment and the login role with a distinctive password are those of spec 001.
from tests.ingestion.conftest import db_env, limited_role, server  # noqa: F401
from tests.support.ingest import IngestEnv
from tests.support.models import ModelDoubles
from tests.support.retrieval import RetrievalEnv

_SETTINGS = ("LOG_FORMAT", "CHUNKERS", "CHUNKERS_BY_DOC_TYPE", "SEARCH_RERANK", "SEARCH_CANDIDATES")


@pytest.fixture
def offline(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> RetrievalEnv:
    """The commands with the model doubles and no database: tests set their own DATABASE_URL."""
    monkeypatch.chdir(tmp_path)  # no stray .env file
    for name in _SETTINGS:
        monkeypatch.delenv(name, raising=False)
    monkeypatch.delenv("DATABASE_URL", raising=False)
    return RetrievalEnv(ModelDoubles(), monkeypatch)


@pytest.fixture
def unmigrated(offline: RetrievalEnv, postgres: PgSchema) -> RetrievalEnv:
    """DATABASE_URL points at an empty schema without migrations."""
    offline.pg = postgres
    offline.setenv("DATABASE_URL", postgres.url)
    return offline


@pytest.fixture
def env(unmigrated: RetrievalEnv) -> RetrievalEnv:
    """A migrated, empty database. Tests insert their chunks with `add_document`."""
    migrate_schema(unmigrated.db)
    return unmigrated


@pytest.fixture
def pipeline(db_env: IngestEnv, monkeypatch: pytest.MonkeyPatch) -> RetrievalEnv:  # noqa: F811
    """A migrated database next to the fake bsee.gov (`bsee`), for tests that run `ingest` and `rechunk`."""
    for name in ("SEARCH_RERANK", "SEARCH_CANDIDATES"):
        monkeypatch.delenv(name, raising=False)
    migrate_schema(db_env.db)
    return RetrievalEnv(ModelDoubles(), monkeypatch, pg=db_env.db, source=db_env)
