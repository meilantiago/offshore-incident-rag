"""The pinned models run locally with `sentence-transformers` (ADR-0004).

This is the only module that imports the model libraries, inside its functions, so that everything else works without
the optional `models` group. Loading never goes online: chunks and queries stay on the machine, and a model whose
files are missing is an error. `download_models` is the one exception.
"""

from __future__ import annotations

import math
import os
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from typing import Any

import httpx

from offshore_rag.retrieval import models
from offshore_rag.retrieval.models import (
    Embedded,
    EmbeddingModelSpec,
    ModelError,
    RerankModelSpec,
    RerankScore,
    Stage,
)

_INSTALL = 'a package of the models group is not installed, run `pip install -e ".[models]"`'
_DOWNLOAD = "the model files are not on this machine or cannot be read, run `offshore-rag models download`"
# Weights, tokenizer and configuration of the two repositories; a file that one of them lacks is ignored.
_MODEL_FILES = (
    "1_Pooling/config.json",
    "config.json",
    "config_sentence_transformers.json",
    "model.safetensors",
    "modules.json",
    "sentence_bert_config.json",
    "special_tokens_map.json",
    "tokenizer.json",
    "tokenizer_config.json",
    "vocab.txt",
)


def _reason(prefix: str, error: Exception) -> str:
    return f"{prefix} ({type(error).__name__}: {' '.join(str(error).split())})"


@contextmanager
def _loading(model: str, stage: Stage) -> Iterator[None]:
    try:
        yield
    except ImportError as e:
        raise ModelError(model=model, stage=stage, reason=_reason(_INSTALL, e)) from e
    except OSError as e:
        raise ModelError(model=model, stage=stage, reason=_reason(_DOWNLOAD, e)) from e
    except (RuntimeError, ValueError) as e:
        raise ModelError(model=model, stage=stage, reason=_reason("it could not be loaded", e)) from e


@contextmanager
def _running(model: str, stage: Stage) -> Iterator[None]:
    try:
        yield
    except (ImportError, OSError, RuntimeError, ValueError) as e:
        raise ModelError(model=model, stage=stage, reason=_reason("it failed while running", e)) from e


def _load(class_name: str, model: str, revision: str) -> Any:
    """A model of the given `sentence_transformers` class, from local files, on the GPU when there is one."""
    os.environ["HF_HUB_OFFLINE"] = "1"  # read by the library when it is imported
    os.environ["HF_HUB_DISABLE_TELEMETRY"] = "1"
    import sentence_transformers
    import torch

    return getattr(sentence_transformers, class_name)(
        model,
        revision=revision,
        local_files_only=True,
        device="cuda" if torch.cuda.is_available() else "cpu",
        # Never 16 bits: a known source of invalid values on GTX 16xx cards.
        model_kwargs={"torch_dtype": torch.float32},
    )


def _token_count(tokenizer: Any, text: str, pair: str | None = None) -> int:
    return len(tokenizer(text, pair, truncation=False, verbose=False)["input_ids"])


class LocalEmbedder:
    def __init__(self, spec: EmbeddingModelSpec) -> None:
        self._spec = spec
        with _loading(spec.model, "embedding"):
            self._model = _load("SentenceTransformer", spec.model, spec.revision)

    def embed_passages(self, texts: Sequence[str]) -> list[Embedded]:
        return self._embed(list(texts))

    def embed_query(self, text: str) -> Embedded:
        return self._embed([self._spec.query_instruction + text])[0]

    def _embed(self, texts: list[str]) -> list[Embedded]:
        if not texts:
            return []
        with _running(self._spec.model, "embedding"):
            limit = self._model.max_seq_length
            truncated = [_token_count(self._model.tokenizer, t) > limit for t in texts]
            rows = self._model.encode(texts, normalize_embeddings=True, convert_to_numpy=True, show_progress_bar=False)
            vectors = [[float(x) for x in row] for row in rows]
        for vector in vectors:
            if len(vector) != self._spec.dimension:
                self._reject(f"a vector has {len(vector)} dimensions instead of {self._spec.dimension}")
            if not all(math.isfinite(x) for x in vector):
                self._reject("a vector has values that are not finite numbers")
        return [Embedded(vector=v, truncated=t) for v, t in zip(vectors, truncated, strict=True)]

    def _reject(self, reason: str) -> None:
        raise ModelError(model=self._spec.model, stage="embedding", reason=reason)


class LocalReranker:
    def __init__(self, spec: RerankModelSpec) -> None:
        self._spec = spec
        with _loading(spec.model, "reranking"):
            self._model = _load("CrossEncoder", spec.model, spec.revision)

    def score(self, query: str, passages: Sequence[str]) -> list[RerankScore]:
        if not passages:
            return []
        with _running(self._spec.model, "reranking"):
            limit = self._model.max_seq_length or self._model.tokenizer.model_max_length
            truncated = [_token_count(self._model.tokenizer, query, p) > limit for p in passages]
            rows = self._model.predict([(query, p) for p in passages], convert_to_numpy=True, show_progress_bar=False)
            scores = [float(x) for x in rows]
        if not all(math.isfinite(s) for s in scores):
            raise ModelError(model=self._spec.model, stage="reranking", reason="a score is not a finite number")
        return [RerankScore(score=s, truncated=t) for s, t in zip(scores, truncated, strict=True)]


def download_models() -> None:
    """Fetch the files of the two pinned commits. The only function here that goes online."""
    os.environ["HF_HUB_OFFLINE"] = "0"
    os.environ["HF_HUB_DISABLE_TELEMETRY"] = "1"
    wanted: tuple[tuple[EmbeddingModelSpec | RerankModelSpec, Stage], ...] = (
        (models.EMBEDDING_MODEL, "embedding"),
        (models.RERANK_MODEL, "reranking"),
    )
    for spec, stage in wanted:
        try:
            from huggingface_hub import snapshot_download

            snapshot_download(spec.model, revision=spec.revision, allow_patterns=list(_MODEL_FILES))
        except ImportError as e:
            raise ModelError(model=spec.model, stage=stage, reason=_reason(_INSTALL, e)) from e
        except (OSError, RuntimeError, ValueError, httpx.HTTPError) as e:
            raise ModelError(model=spec.model, stage=stage, reason=_reason("the download failed", e)) from e
