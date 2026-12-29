"""Pinned model specs and `ModelError` (spec 003, ADR-0004)."""

from __future__ import annotations

import re
import subprocess
import sys

import pytest

from offshore_rag.retrieval import models


@pytest.mark.parametrize("spec", [models.EMBEDDING_MODEL, models.RERANK_MODEL], ids=["embedding", "reranking"])
def test_models_are_pinned_to_a_full_commit_hash(spec: models.EmbeddingModelSpec | models.RerankModelSpec) -> None:
    assert re.fullmatch(r"[0-9a-f]{40}", spec.revision)


def test_the_models_are_those_of_adr_0004() -> None:
    assert models.EMBEDDING_MODEL.model == "BAAI/bge-small-en-v1.5"
    assert models.EMBEDDING_MODEL.revision == "5c38ec7c405ec4b44b94cc5a9bb96e735b38267a"
    assert models.EMBEDDING_MODEL.dimension == 384
    assert models.EMBEDDING_MODEL.query_instruction == "Represent this sentence for searching relevant passages: "
    assert models.RERANK_MODEL.model == "cross-encoder/ms-marco-MiniLM-L6-v2"
    assert models.RERANK_MODEL.revision == "233902d25c440f23af6f7d6e94d2946bac0bee0a"
    assert models.TEXT_FORM


@pytest.mark.parametrize("stage", ["embedding", "reranking"])
def test_ac_003_11_model_error_names_model_stage_and_reason(stage: models.Stage) -> None:
    """AC-003-11: the message names the model and the stage that failed."""
    error = models.ModelError(model="org/some-model", stage=stage, reason="out of memory")
    assert (error.model, error.stage, error.reason) == ("org/some-model", stage, "out of memory")
    for part in ("org/some-model", stage, "out of memory"):
        assert part in str(error)


def test_importing_the_models_module_loads_no_model_library() -> None:
    # A fresh interpreter: other tests of the same run may have imported or stubbed them.
    code = (
        "import sys, offshore_rag.retrieval.models; "
        "print(sorted({'sentence_transformers', 'torch'} & set(sys.modules)))"
    )
    done = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=True)
    assert done.stdout.strip() == "[]"
