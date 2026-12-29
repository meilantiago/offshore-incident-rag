"""The pinned models run locally with `sentence-transformers` (ADR-0004).

This is the only module that imports the model libraries, inside its functions, so that everything else works without
the optional `models` group. Loading never goes online: chunks and queries stay on the machine, and a model whose
files are missing is an error. `download_models` is the one exception.

The libraries raise errors of many unrelated types, some derived directly from `Exception`, so loading and running
turn any of them into a `ModelError` that names its type and keeps it as the cause.
"""

from __future__ import annotations

import math
import os
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from pathlib import Path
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

_Spec = EmbeddingModelSpec | RerankModelSpec

_INSTALL = 'a package of the models group is not installed, run `pip install -e ".[models]"`'
_RUN_DOWNLOAD = "run `offshore-rag models download`"
_UNREADABLE = f"the model files are not on this machine or cannot be read, {_RUN_DOWNLOAD}"
# Every file that each pinned commit needs: what is downloaded, and what must be there for a model to be used.
_TOKENIZER_FILES = ("special_tokens_map.json", "tokenizer.json", "tokenizer_config.json", "vocab.txt")
_EMBEDDING_FILES = (
    "1_Pooling/config.json",
    "config.json",
    "config_sentence_transformers.json",
    "model.safetensors",
    "modules.json",
    "sentence_bert_config.json",
    *_TOKENIZER_FILES,
)
_RERANK_FILES = ("config.json", "model.safetensors", *_TOKENIZER_FILES)


def _reason(prefix: str, error: Exception) -> str:
    return f"{prefix} ({type(error).__name__}: {' '.join(str(error).split())})"


def _cache_dir() -> str | None:
    """Where `sentence-transformers` reads the models; None is the default folder of `huggingface_hub`."""
    return os.environ.get("SENTENCE_TRANSFORMERS_HOME")


def _cached_files(spec: _Spec, files: Sequence[str]) -> dict[str, Path]:
    """Those of the given files of the pinned commit that are on this machine."""
    from huggingface_hub import try_to_load_from_cache

    found = {f: try_to_load_from_cache(spec.model, f, cache_dir=_cache_dir(), revision=spec.revision) for f in files}
    # Not a path when the file is not there: None, or a marker that the repository does not have it.
    return {f: Path(path) for f, path in found.items() if isinstance(path, str)}


def _missing_files(files: Sequence[str], cached: dict[str, Path]) -> str | None:
    """The error for the files that are not on this machine; None when they all are."""
    missing = [f for f in files if f not in cached]
    if not missing:
        return None
    which = f"model files are missing on this machine: {', '.join(missing)}"
    return f"{which if cached else 'the model files are not on this machine'}, {_RUN_DOWNLOAD}"


@contextmanager
def _running(model: str, stage: Stage) -> Iterator[None]:
    try:
        yield
    except Exception as e:
        raise ModelError(model=model, stage=stage, reason=_reason("it failed while running", e)) from e


def _library_model(class_name: str, spec: _Spec) -> Any:
    """A model of the given `sentence_transformers` class, from local files, on the GPU when there is one."""
    os.environ["HF_HUB_OFFLINE"] = "1"  # read by the library when it is imported
    os.environ["HF_HUB_DISABLE_TELEMETRY"] = "1"
    import sentence_transformers
    import torch

    return getattr(sentence_transformers, class_name)(
        spec.model,
        revision=spec.revision,
        local_files_only=True,
        device="cuda" if torch.cuda.is_available() else "cpu",
        # Never 16 bits: a known source of invalid values on GTX 16xx cards.
        model_kwargs={"torch_dtype": torch.float32},
    )


def _load_failure(spec: _Spec, files: Sequence[str]) -> str:
    """What to do about a model that the library could not load."""
    try:
        cached = _cached_files(spec, files)
    except (ImportError, OSError):  # the caller reports the error of the library, which came first
        return _UNREADABLE
    if missing := _missing_files(files, cached):
        return missing
    # The download skips a file that exists, whatever is in it, so the damaged one has to go first.
    folder = cached["config.json"].parents[2]  # <folder of the model>/snapshots/<commit>/config.json
    return f"it could not be loaded; if its files are damaged, delete the folder {folder} and {_RUN_DOWNLOAD}"


def _load(class_name: str, spec: _Spec, stage: Stage, files: Sequence[str]) -> Any:
    try:
        model = _library_model(class_name, spec)
        # Without some of the files the library builds a different model and does not complain.
        missing = _missing_files(files, _cached_files(spec, files))
    except ImportError as e:
        raise ModelError(model=spec.model, stage=stage, reason=_reason(_INSTALL, e)) from e
    except Exception as e:
        raise ModelError(model=spec.model, stage=stage, reason=_reason(_load_failure(spec, files), e)) from e
    if missing:
        raise ModelError(model=spec.model, stage=stage, reason=missing)
    return model


def _token_count(tokenizer: Any, text: str, pair: str | None = None) -> int:
    return len(tokenizer(text, pair, truncation=False, verbose=False)["input_ids"])


class LocalEmbedder:
    def __init__(self, spec: EmbeddingModelSpec) -> None:
        self._spec = spec
        self._model = _load("SentenceTransformer", spec, "embedding", _EMBEDDING_FILES)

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
        self._model = _load("CrossEncoder", spec, "reranking", _RERANK_FILES)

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
    wanted: tuple[tuple[_Spec, Stage, Sequence[str]], ...] = (
        (models.EMBEDDING_MODEL, "embedding", _EMBEDDING_FILES),
        (models.RERANK_MODEL, "reranking", _RERANK_FILES),
    )
    for spec, stage, files in wanted:
        try:
            from huggingface_hub import snapshot_download

            snapshot_download(spec.model, revision=spec.revision, allow_patterns=list(files), cache_dir=_cache_dir())
        except ImportError as e:
            raise ModelError(model=spec.model, stage=stage, reason=_reason(_INSTALL, e)) from e
        except (OSError, RuntimeError, ValueError, httpx.HTTPError) as e:
            raise ModelError(model=spec.model, stage=stage, reason=_reason("the download failed", e)) from e
