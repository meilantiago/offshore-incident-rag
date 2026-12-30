"""The two pinned models themselves, loaded from the local files (spec 003 T13).

Marked `llm`: left out of every run that does not ask for it with `-m llm`, so CI never needs the models. When it is
asked for on a machine without the packages or the files, it fails; it is never skipped. It downloads nothing:
`pip install -e ".[models]"` and `offshore-rag models download` come first.
"""

from __future__ import annotations

import math
import shutil
import tempfile
from collections.abc import Iterator
from pathlib import Path

import pytest

from offshore_rag.retrieval import models

pytestmark = pytest.mark.llm

QUERY = "What caused the crane boom to fail?"
RELEVANT = "The crane boom collapsed because a corroded wire rope parted while the operator was lifting a load."
UNRELATED = "The galley menu for the week includes fish on Friday and fresh fruit every morning."
TOO_LONG = "The crane operator lowered the load onto the deck of the platform. " * 60  # over 512 tokens


@pytest.fixture(scope="module")
def embedder() -> models.Embedder:
    return models.load_embedder(models.EMBEDDING_MODEL)


@pytest.fixture(scope="module")
def reranker() -> models.Reranker:
    return models.load_reranker(models.RERANK_MODEL)


def _similarity(a: models.Embedded, b: models.Embedded) -> float:
    return sum(x * y for x, y in zip(a.vector, b.vector, strict=True))  # cosine, the vectors being normalized


def test_ac_003_11_vectors_have_384_dimensions_and_are_normalized(embedder: models.Embedder) -> None:
    """AC-003-11: the embedding model loads from local files and runs."""
    embedded = [embedder.embed_query(QUERY), *embedder.embed_passages([RELEVANT, UNRELATED])]

    for e in embedded:
        assert len(e.vector) == 384
        assert math.isclose(math.hypot(*e.vector), 1.0, abs_tol=1e-4)
        assert not e.truncated


def test_ac_003_03_a_text_over_512_tokens_is_truncated(embedder: models.Embedder) -> None:
    """AC-003-03: the chunk is embedded from the part that fits, and marked."""
    [embedded] = embedder.embed_passages([TOO_LONG])

    assert embedded.truncated
    assert len(embedded.vector) == 384
    assert embedder.embed_query(TOO_LONG).truncated


def test_ac_003_11_the_embedding_model_puts_the_relevant_passage_first(embedder: models.Embedder) -> None:
    """AC-003-11: the loaded model gives meaningful vectors."""
    query = embedder.embed_query(QUERY)
    relevant, unrelated = embedder.embed_passages([RELEVANT, UNRELATED])

    assert _similarity(query, relevant) > _similarity(query, unrelated)


def test_ac_003_11_the_reranking_model_puts_the_relevant_passage_first(reranker: models.Reranker) -> None:
    """AC-003-11: the reranking model loads from local files and scores pairs."""
    relevant, unrelated = reranker.score(QUERY, [RELEVANT, UNRELATED])

    assert relevant.score > unrelated.score
    assert not relevant.truncated and not unrelated.truncated


# -- incomplete and damaged files --------------------------------------------------------------------------------
@pytest.fixture(scope="module")
def copied_models() -> Iterator[Path]:
    """A cache folder with a copy of both models, deleted at the end: the real files are never touched."""
    from huggingface_hub import constants

    with tempfile.TemporaryDirectory() as folder:
        for spec in (models.EMBEDDING_MODEL, models.RERANK_MODEL):
            name = f"models--{spec.model.replace('/', '--')}"
            snapshot = Path(name, "snapshots", spec.revision)
            shutil.copytree(Path(constants.HF_HUB_CACHE) / snapshot, Path(folder) / snapshot)
        yield Path(folder)


def _load_with(
    monkeypatch: pytest.MonkeyPatch, cache: Path, stage: str, file: str, content: bytes | None
) -> models.ModelError:
    """The error of loading the copied model with one file replaced, or removed when there is no content."""
    spec = models.EMBEDDING_MODEL if stage == "embedding" else models.RERANK_MODEL
    path = cache / f"models--{spec.model.replace('/', '--')}" / "snapshots" / spec.revision / file
    monkeypatch.setenv("SENTENCE_TRANSFORMERS_HOME", str(cache))
    aside = path.rename(path.with_name(f"{path.name}.aside"))
    try:
        if content is not None:
            path.write_bytes(content)
        with pytest.raises(models.ModelError) as e:
            if stage == "embedding":
                models.load_embedder(models.EMBEDDING_MODEL)
            else:
                models.load_reranker(models.RERANK_MODEL)
    finally:
        aside.replace(path)
    assert e.value.stage == stage and spec.model in str(e.value)
    return e.value


@pytest.mark.parametrize(
    ("stage", "file"),
    [
        ("embedding", "modules.json"),  # the library builds another pipeline without a word
        ("embedding", "1_Pooling/config.json"),
        ("embedding", "sentence_bert_config.json"),
        ("reranking", "tokenizer.json"),
        ("reranking", "model.safetensors"),
    ],
)
def test_ac_003_11_a_model_with_a_missing_file_is_not_used(
    monkeypatch: pytest.MonkeyPatch, copied_models: Path, stage: str, file: str
) -> None:
    """AC-003-11: the error names the file and the download, whatever the library makes of its absence."""
    error = _load_with(monkeypatch, copied_models, stage, file, content=None)

    assert f"missing on this machine: {file}, run `offshore-rag models download`" in str(error)


@pytest.mark.parametrize("stage", ["embedding", "reranking"])
def test_ac_003_11_truncated_weights_name_the_folder_to_delete(
    monkeypatch: pytest.MonkeyPatch, copied_models: Path, stage: str
) -> None:
    """AC-003-11: the weights file exists, so the download alone would not replace it."""
    error = _load_with(monkeypatch, copied_models, stage, "model.safetensors", content=b"\x00" * 100)

    assert f"delete the folder {copied_models}" in str(error) and "`offshore-rag models download`" in str(error)
