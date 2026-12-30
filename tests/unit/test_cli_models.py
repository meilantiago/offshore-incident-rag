"""`offshore-rag models download`, against a stub `huggingface_hub`: nothing is downloaded (spec 003 T12)."""

from __future__ import annotations

import sys
from pathlib import Path
from types import ModuleType
from typing import Any

import httpx
import pytest
from typer.testing import CliRunner, Result

from offshore_rag.cli import app
from offshore_rag.retrieval import models

EMBEDDING = models.EMBEDDING_MODEL
RERANKING = models.RERANK_MODEL


@pytest.fixture(autouse=True)
def no_database(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """The command needs no database: none is configured, and no stray .env file is read."""
    monkeypatch.chdir(tmp_path)
    for name in ("DATABASE_URL", "LOG_FORMAT"):
        monkeypatch.delenv(name, raising=False)
    for name in ("HF_HUB_OFFLINE", "HF_HUB_DISABLE_TELEMETRY"):
        monkeypatch.setenv(name, "")  # restored after the test, whatever the command sets


def _hub(monkeypatch: pytest.MonkeyPatch, fails: str | None = None) -> list[str]:
    """Stub the downloader. `fails` is the model whose download breaks."""
    downloaded: list[str] = []

    def snapshot_download(repo_id: str, **kwargs: Any) -> str:
        if repo_id == fails:
            raise httpx.ConnectError("no route to host")
        downloaded.append(repo_id)
        return "path"

    hub: Any = ModuleType("huggingface_hub")
    hub.snapshot_download = snapshot_download
    monkeypatch.setitem(sys.modules, "huggingface_hub", hub)
    return downloaded


def _download() -> Result:
    return CliRunner().invoke(app, ["models", "download"])


def test_ac_003_11_download_names_both_models_and_commits(monkeypatch: pytest.MonkeyPatch) -> None:
    """AC-003-11: the command that the missing-files error names exists and fetches both pinned models."""
    downloaded = _hub(monkeypatch)

    result = _download()

    assert result.exit_code == 0, result.output
    assert downloaded == [EMBEDDING.model, RERANKING.model]
    for spec in (EMBEDDING, RERANKING):
        assert f"{spec.model} at commit {spec.revision}" in result.stdout


@pytest.mark.parametrize("spec", [EMBEDDING, RERANKING], ids=["embedding", "reranking"])
def test_ac_003_11_a_download_failure_names_the_model(
    monkeypatch: pytest.MonkeyPatch, spec: models.EmbeddingModelSpec | models.RerankModelSpec
) -> None:
    """AC-003-11: exit 1, the model that failed and no success message."""
    _hub(monkeypatch, fails=spec.model)

    result = _download()

    assert result.exit_code == 1, result.output
    assert spec.model in result.stderr and "no route to host" in result.stderr
    assert result.stdout == ""


def test_ac_003_11_a_missing_package_names_the_install_command(monkeypatch: pytest.MonkeyPatch) -> None:
    """AC-003-11: the optional `models` group is not installed."""
    monkeypatch.setitem(sys.modules, "huggingface_hub", None)  # makes `import` raise ImportError

    result = _download()

    assert result.exit_code == 1, result.output
    assert 'pip install -e ".[models]"' in result.stderr
