"""The `sentence-transformers` implementations, against stub libraries: nothing is installed or downloaded."""

from __future__ import annotations

import os
import sys
from collections.abc import Sequence
from importlib.abc import Loader, MetaPathFinder
from importlib.machinery import ModuleSpec
from types import ModuleType, SimpleNamespace
from typing import Any

import httpx
import pytest

from offshore_rag.retrieval import models
from offshore_rag.retrieval.local_models import download_models

EMBEDDING = models.EMBEDDING_MODEL
RERANKING = models.RERANK_MODEL
LIMIT = 20  # tokens; the stub tokenizer makes one per word, plus two


class Tokenizer:
    model_max_length = LIMIT

    def __call__(self, text: str, pair: str | None = None, *, truncation: bool, verbose: bool) -> dict[str, list[int]]:
        assert truncation is False, "the length must be counted without truncation"
        words = text.split() + (pair.split() if pair else [])
        return {"input_ids": [0] * (len(words) + 2)}


class Library:
    """A stand-in for `sentence_transformers` that records what it is asked to do."""

    def __init__(self) -> None:
        self.requested: list[tuple[str, dict[str, Any]]] = []
        self.encoded: list[str] = []
        self.pairs: list[tuple[str, str]] = []
        self.environment: dict[str, str] = {}  # as it was when the library was imported
        self.load_error: Exception | None = None
        self.run_error: Exception | None = None
        self.vector: list[float] = [1.0] + [0.0] * (EMBEDDING.dimension - 1)
        self.score = 0.5
        self.max_length: int | None = LIMIT

    def module(self) -> ModuleType:
        library = self

        class Model:
            tokenizer = Tokenizer()
            max_seq_length = LIMIT

            def __init__(self, name: str, **kwargs: Any) -> None:
                if library.load_error is not None:
                    raise library.load_error
                library.requested.append((name, kwargs))
                self.max_length = library.max_length

            def encode(self, texts: Sequence[str], **kwargs: Any) -> list[list[float]]:
                assert kwargs["normalize_embeddings"] is True
                if library.run_error is not None:
                    raise library.run_error
                library.encoded.extend(texts)
                return [library.vector for _ in texts]

            def predict(self, pairs: Sequence[tuple[str, str]], **kwargs: Any) -> list[float]:
                if library.run_error is not None:
                    raise library.run_error
                library.pairs.extend(pairs)
                return [library.score for _ in pairs]

        module: Any = ModuleType("sentence_transformers")
        module.SentenceTransformer = module.CrossEncoder = Model
        return module


class _Importer(MetaPathFinder, Loader):
    """Hands out the stub on a real `import`, so the environment at that moment can be recorded."""

    def __init__(self, library: Library) -> None:
        self.library = library

    def find_spec(self, fullname: str, path: object, target: object = None) -> ModuleSpec | None:
        return ModuleSpec(fullname, self) if fullname == "sentence_transformers" else None

    def create_module(self, spec: ModuleSpec) -> ModuleType:
        self.library.environment = dict(os.environ)
        return self.library.module()

    def exec_module(self, module: ModuleType) -> None:
        return None


def _torch(*, gpu: bool) -> ModuleType:
    torch: Any = ModuleType("torch")
    torch.cuda = SimpleNamespace(is_available=lambda: gpu)
    torch.float32 = "float32"
    return torch


@pytest.fixture(autouse=True)
def environment(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in ("HF_HUB_OFFLINE", "HF_HUB_DISABLE_TELEMETRY"):
        monkeypatch.setenv(name, "")  # restored after the test, whatever the code under test sets
        monkeypatch.delenv(name)


@pytest.fixture
def library(monkeypatch: pytest.MonkeyPatch) -> Library:
    stub = Library()
    monkeypatch.delitem(sys.modules, "sentence_transformers", raising=False)
    monkeypatch.setattr(sys, "meta_path", [_Importer(stub), *sys.meta_path])
    monkeypatch.setitem(sys.modules, "torch", _torch(gpu=False))
    yield stub
    sys.modules.pop("sentence_transformers", None)


@pytest.mark.parametrize("gpu", [False, True], ids=["cpu", "gpu"])
def test_models_load_pinned_offline_and_in_32_bits(
    library: Library, monkeypatch: pytest.MonkeyPatch, gpu: bool
) -> None:
    monkeypatch.setitem(sys.modules, "torch", _torch(gpu=gpu))

    models.load_embedder(EMBEDDING)
    models.load_reranker(RERANKING)

    expected = {
        "local_files_only": True,
        "device": "cuda" if gpu else "cpu",
        "model_kwargs": {"torch_dtype": "float32"},
    }
    assert library.requested == [
        (EMBEDDING.model, {"revision": EMBEDDING.revision, **expected}),
        (RERANKING.model, {"revision": RERANKING.revision, **expected}),
    ]
    assert library.environment["HF_HUB_OFFLINE"] == "1"
    assert library.environment["HF_HUB_DISABLE_TELEMETRY"] == "1"


def test_instruction_is_added_to_queries_and_not_to_passages(library: Library) -> None:
    embedder = models.load_embedder(EMBEDDING)

    passages = embedder.embed_passages(["the sling parted", "a valve leaked"])
    query = embedder.embed_query("sling failure")

    assert library.encoded == ["the sling parted", "a valve leaked", EMBEDDING.query_instruction + "sling failure"]
    assert [len(p.vector) for p in passages] == [EMBEDDING.dimension] * 2
    assert list(query.vector) == library.vector
    assert embedder.embed_passages([]) == []


def test_ac_003_03_passage_is_truncated_above_the_limit_and_not_at_it(library: Library) -> None:
    """AC-003-03: over the limit means more tokens, counted without truncation, than the model reads."""
    embedder = models.load_embedder(EMBEDDING)

    at, above = embedder.embed_passages([" ".join(["w"] * (LIMIT - 2)), " ".join(["w"] * (LIMIT - 1))])

    assert (at.truncated, above.truncated) == (False, True)


def test_ac_003_03_query_limit_counts_the_instruction(library: Library) -> None:
    """AC-003-03: the instruction takes part of the query's room."""
    embedder = models.load_embedder(EMBEDDING)
    room = LIMIT - 2 - len(EMBEDDING.query_instruction.split())

    assert embedder.embed_query(" ".join(["w"] * room)).truncated is False
    assert embedder.embed_query(" ".join(["w"] * (room + 1))).truncated is True


@pytest.mark.parametrize("max_length", [LIMIT, None], ids=["set", "from the tokenizer"])
def test_reranker_scores_pairs_and_marks_the_truncated_ones(library: Library, max_length: int | None) -> None:
    library.max_length = max_length
    reranker = models.load_reranker(RERANKING)
    short, long = " ".join(["w"] * (LIMIT - 3)), " ".join(["w"] * (LIMIT - 2))

    scores = reranker.score("q", [short, long])

    assert library.pairs == [("q", short), ("q", long)]
    assert [(s.score, s.truncated) for s in scores] == [(0.5, False), (0.5, True)]
    assert reranker.score("q", []) == []


def _load(stage: str) -> Any:
    return models.load_embedder(EMBEDDING) if stage == "embedding" else models.load_reranker(RERANKING)


def _run(stage: str, model: Any) -> None:
    if stage == "embedding":
        model.embed_passages(["text"])
    else:
        model.score("q", ["text"])


def _assert_error(error: models.ModelError, stage: str, reason: str) -> None:
    assert error.stage == stage
    assert error.model == (EMBEDDING.model if stage == "embedding" else RERANKING.model)
    assert reason in str(error)


STAGES = ("embedding", "reranking")
ERRORS = (ImportError, OSError, RuntimeError, ValueError)


@pytest.mark.parametrize("stage", STAGES)
@pytest.mark.parametrize("error", ERRORS)
def test_ac_003_11_library_errors_on_load_become_model_errors(
    library: Library, stage: str, error: type[Exception]
) -> None:
    """AC-003-11: a model that cannot be loaded."""
    library.load_error = error("boom")

    with pytest.raises(models.ModelError) as e:
        _load(stage)

    _assert_error(e.value, stage, "boom")


@pytest.mark.parametrize("stage", STAGES)
@pytest.mark.parametrize("error", ERRORS)
def test_ac_003_11_library_errors_while_running_become_model_errors(
    library: Library, stage: str, error: type[Exception]
) -> None:
    """AC-003-11: a model that fails while running."""
    model = _load(stage)
    library.run_error = error("out of memory")

    with pytest.raises(models.ModelError) as e:
        _run(stage, model)

    _assert_error(e.value, stage, "out of memory")


@pytest.mark.parametrize("stage", STAGES)
def test_ac_003_11_missing_files_name_the_download_command(library: Library, stage: str) -> None:
    """AC-003-11: model files not on the machine."""
    library.load_error = OSError("not in the local cache")

    with pytest.raises(models.ModelError, match="offshore-rag models download"):
        _load(stage)


@pytest.mark.parametrize("stage", STAGES)
@pytest.mark.parametrize("package", ["sentence_transformers", "torch"])
def test_ac_003_11_missing_package_names_the_install_command(
    monkeypatch: pytest.MonkeyPatch, library: Library, package: str, stage: str
) -> None:
    """AC-003-11: the optional `models` group is not installed."""
    monkeypatch.setitem(sys.modules, package, None)  # makes `import` raise ImportError

    with pytest.raises(models.ModelError) as e:
        _load(stage)

    _assert_error(e.value, stage, 'pip install -e ".[models]"')


@pytest.mark.parametrize(
    "vector",
    [
        pytest.param([1.0, 0.0], id="wrong dimension"),
        pytest.param([float("nan")] * EMBEDDING.dimension, id="nan"),
        pytest.param([float("inf")] + [0.0] * (EMBEDDING.dimension - 1), id="infinite"),
    ],
)
def test_invalid_vectors_are_rejected(library: Library, vector: list[float]) -> None:
    library.vector = vector
    embedder = models.load_embedder(EMBEDDING)

    with pytest.raises(models.ModelError):
        embedder.embed_passages(["text"])
    with pytest.raises(models.ModelError):
        embedder.embed_query("text")


def test_non_finite_scores_are_rejected(library: Library) -> None:
    library.score = float("nan")

    with pytest.raises(models.ModelError):
        models.load_reranker(RERANKING).score("q", ["text"])


# -- download ----------------------------------------------------------------------------------------------------
def _hub(monkeypatch: pytest.MonkeyPatch, error: Exception | None = None) -> list[tuple[str, dict[str, Any]]]:
    requested: list[tuple[str, dict[str, Any]]] = []

    def snapshot_download(repo_id: str, **kwargs: Any) -> str:
        if error is not None:
            raise error
        requested.append((repo_id, {**kwargs, "offline": os.environ.get("HF_HUB_OFFLINE")}))
        return "path"

    hub: Any = ModuleType("huggingface_hub")
    hub.snapshot_download = snapshot_download
    monkeypatch.setitem(sys.modules, "huggingface_hub", hub)
    return requested


def test_download_models_asks_only_for_the_pinned_commits_and_the_needed_files(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    requested = _hub(monkeypatch)
    monkeypatch.setenv("HF_HUB_OFFLINE", "1")  # the one command that goes online

    download_models()

    assert [(name, kwargs["revision"]) for name, kwargs in requested] == [
        (EMBEDDING.model, EMBEDDING.revision),
        (RERANKING.model, RERANKING.revision),
    ]
    for _, kwargs in requested:
        assert kwargs["offline"] == "0"
        files = kwargs["allow_patterns"]
        assert {"config.json", "model.safetensors", "tokenizer.json", "vocab.txt"} <= set(files)
        assert not any("*" in f or f.endswith((".bin", ".onnx", ".h5", ".msgpack")) for f in files)


@pytest.mark.parametrize(
    "error", [OSError("no route"), httpx.ReadTimeout("no route"), ValueError("no route")], ids=type
)
def test_download_failure_is_a_model_error(monkeypatch: pytest.MonkeyPatch, error: Exception) -> None:
    _hub(monkeypatch, error)

    with pytest.raises(models.ModelError) as e:
        download_models()

    _assert_error(e.value, "embedding", "no route")


def test_download_without_the_package_names_the_install_command(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setitem(sys.modules, "huggingface_hub", None)

    with pytest.raises(models.ModelError) as e:
        download_models()

    _assert_error(e.value, "embedding", 'pip install -e ".[models]"')
