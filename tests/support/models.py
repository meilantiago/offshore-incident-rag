"""Deterministic doubles of the embedding and reranking models (spec 003, plan.md#Test doubles).

They exist only here and are never imported from `src/`. `ModelDoubles.install` puts them on the seam of
`offshore_rag.retrieval.models` (plan.md#Model interfaces): the attributes `EMBEDDING_MODEL`, `RERANK_MODEL`,
`load_embedder` and `load_reranker`.

- The embedder maps concept words to axes, so a test decides which texts are close without sharing words. Texts with
  no concept word all get the same vector, which is how a test builds ties.
- The reranker prefers the passages that contain given markers; every other passage is tied.

Everything the production code sends to them is recorded, so tests can check what a model received or that no model
was loaded.
"""

from __future__ import annotations

import importlib
import math
import re
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field, replace
from typing import Any

import pytest

EMBEDDING = "embedding"
RERANKING = "reranking"

# The names do not contain the words "embedding" or "reranking": an error must name the stage by itself.
EMBED_MODEL = "test-org/vectors-small"
EMBED_REVISION = "a1" * 20
RERANK_MODEL = "test-org/pairwise-small"
RERANK_REVISION = "b2" * 20
MODEL_NAMES = {EMBEDDING: EMBED_MODEL, RERANKING: RERANK_MODEL}

CONCEPTS: tuple[frozenset[str], ...] = (
    frozenset({"rigging", "sling", "slings", "strap", "parted", "snapped"}),
    frozenset({"crane", "boom", "load", "loads", "lift"}),
    frozenset({"fire", "flames", "ignited", "smoke", "burned"}),
    frozenset({"injury", "injured", "hurt", "hospital"}),
    frozenset({"pressure", "valve", "leak", "gas"}),
    frozenset({"permit", "procedure", "procedures", "policy"}),
    frozenset({"wind", "storm", "waves", "weather"}),
)
_COMMON_AXIS_WEIGHT = 0.25  # in every text, so a text without concept words still has a direction
DIMENSION = len(CONCEPTS) + 1


def concept_vector(text: str) -> list[float]:
    """Normalized counts of concept words per axis, plus the axis shared by every text."""
    tokens = re.findall(r"[a-z0-9]+", text.lower())
    raw = [float(sum(t in concept for t in tokens)) for concept in CONCEPTS] + [_COMMON_AXIS_WEIGHT]
    length = math.sqrt(sum(x * x for x in raw))
    return [x / length for x in raw]


def _models() -> Any:
    return importlib.import_module("offshore_rag.retrieval.models")


def model_error(stage: str) -> BaseException:
    error: BaseException = _models().ModelError(
        model=MODEL_NAMES[stage], stage=stage, reason="the test double was told to fail"
    )
    return error


@dataclass
class ModelDoubles:
    """What the doubles do (set by the test) and what they received during the last command."""

    # behaviour
    input_limit: int | None = None  # in words; longer inputs are embedded from their beginning and marked truncated
    preferred: tuple[str, ...] = ()  # markers in order of preference: passages with the first one score highest
    fails_to_load: set[str] = field(default_factory=set)  # stages
    fails_to_run: set[str] = field(default_factory=set)  # stages
    stop_after_batches: int | None = None  # embed_passages raises after this many successful calls
    stop_with: Callable[[], BaseException] = lambda: model_error(EMBEDDING)
    real_loaders: set[str] = field(default_factory=set)  # stages whose production loader stays in place

    # log of the last command
    loaded: list[str] = field(default_factory=list)
    batches: list[list[str]] = field(default_factory=list)
    queries: list[str] = field(default_factory=list)

    _production: dict[str, Any] = field(default_factory=dict)  # the loaders replaced by `install`

    @property
    def passages(self) -> list[str]:
        """Every text embedded as a passage, in order."""
        return [text for batch in self.batches for text in batch]

    def clear_log(self) -> None:
        self.loaded.clear()
        self.batches.clear()
        self.queries.clear()

    def install(self, monkeypatch: pytest.MonkeyPatch) -> None:
        models = _models()
        if models.EMBEDDING_MODEL.model != EMBED_MODEL:
            embedding = replace(models.EMBEDDING_MODEL, model=EMBED_MODEL, revision=EMBED_REVISION, dimension=DIMENSION)
            monkeypatch.setattr(models, "EMBEDDING_MODEL", embedding)
            monkeypatch.setattr(
                models, "RERANK_MODEL", replace(models.RERANK_MODEL, model=RERANK_MODEL, revision=RERANK_REVISION)
            )
            self._production = {EMBEDDING: models.load_embedder, RERANKING: models.load_reranker}
        doubles = {EMBEDDING: self._load_embedder, RERANKING: self._load_reranker}
        loaders = {**doubles, **{stage: self._production[stage] for stage in self.real_loaders}}
        monkeypatch.setattr(models, "load_embedder", loaders[EMBEDDING])
        monkeypatch.setattr(models, "load_reranker", loaders[RERANKING])

    def _load(self, stage: str) -> None:
        self.loaded.append(stage)
        if stage in self.fails_to_load:
            raise model_error(stage)

    def _load_embedder(self, spec: Any) -> EmbedderDouble:
        self._load(EMBEDDING)
        return EmbedderDouble(self)

    def _load_reranker(self, spec: Any) -> RerankerDouble:
        self._load(RERANKING)
        return RerankerDouble(self)


@dataclass
class EmbedderDouble:
    doubles: ModelDoubles

    def _embed(self, text: str) -> Any:
        limit = self.doubles.input_limit
        words = text.split()
        truncated = limit is not None and len(words) > limit
        seen = " ".join(words[:limit]) if truncated else text
        return _models().Embedded(vector=concept_vector(seen), truncated=truncated)

    def embed_passages(self, texts: Sequence[str]) -> list[Any]:
        d = self.doubles
        if EMBEDDING in d.fails_to_run:
            raise model_error(EMBEDDING)
        if d.stop_after_batches is not None and len(d.batches) >= d.stop_after_batches:
            raise d.stop_with()
        d.batches.append(list(texts))
        return [self._embed(t) for t in texts]

    def embed_query(self, text: str) -> Any:
        if EMBEDDING in self.doubles.fails_to_run:
            raise model_error(EMBEDDING)
        self.doubles.queries.append(text)
        return self._embed(text)


@dataclass
class RerankerDouble:
    doubles: ModelDoubles

    def score(self, query: str, passages: Sequence[str]) -> list[Any]:
        if RERANKING in self.doubles.fails_to_run:
            raise model_error(RERANKING)
        markers = self.doubles.preferred
        scores = [max((len(markers) - i for i, m in enumerate(markers) if m in p), default=0) for p in passages]
        return [_models().RerankScore(score=float(s), truncated=False) for s in scores]
