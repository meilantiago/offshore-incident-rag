"""Fixtures for the retrieval evaluation acceptance tests (spec 004). Helpers are in tests/support/evaluation.py.

Every test works in its own temporary directory, where `eval/`, `corpus/` and `data/` are the default relative paths.
"""

from __future__ import annotations

from pathlib import Path

import pytest

# The operator environments of specs 001 and 003: databases, model doubles and the fake bsee.gov.
from tests.retrieval.conftest import (  # noqa: F401
    db_env,
    env,
    limited_role,
    offline,
    pipeline,
    server,
    unmigrated,
)
from tests.support.evaluation import EvalEnv
from tests.support.retrieval import RetrievalEnv


def _with_default_paths(base: RetrievalEnv, root: Path) -> EvalEnv:
    for name in ("DATA_DIR", "MANIFEST_PATH"):
        base.monkeypatch.delenv(name, raising=False)
    return EvalEnv.wrap(base, root)


@pytest.fixture
def offline_eval(offline: RetrievalEnv, tmp_path: Path) -> EvalEnv:  # noqa: F811
    """No database: tests set their own DATABASE_URL."""
    return _with_default_paths(offline, tmp_path)


@pytest.fixture
def unmigrated_eval(unmigrated: RetrievalEnv, tmp_path: Path) -> EvalEnv:  # noqa: F811
    """DATABASE_URL points at an empty schema without migrations."""
    return _with_default_paths(unmigrated, tmp_path)


@pytest.fixture
def ev(env: RetrievalEnv, tmp_path: Path) -> EvalEnv:  # noqa: F811
    """A migrated, empty database. Tests insert documents with `add_report`."""
    return _with_default_paths(env, tmp_path)


@pytest.fixture
def pipeline_eval(pipeline: RetrievalEnv, tmp_path: Path) -> EvalEnv:  # noqa: F811
    """A migrated database next to the fake bsee.gov, for tests that ingest real PDFs with the real chunkers."""
    return EvalEnv.wrap(pipeline, tmp_path)
