"""`run_retrieval_evaluation`: order of the checks, what is measured and which errors end it (spec 004 T10)."""

from __future__ import annotations

import itertools
from collections.abc import Callable, Collection, Iterator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass, field, replace
from datetime import date
from fractions import Fraction
from pathlib import Path
from typing import Any

import psycopg
import pytest
from structlog.testing import capture_logs

from offshore_rag.evaluation.golden import GoldenItem, GoldenSet, Passage
from offshore_rag.evaluation.run import (
    STRATEGIES,
    EvaluationError,
    EvaluationInputs,
    RetrievalEvaluation,
    SearchSettings,
    load_inputs,
    run_check,
    run_retrieval_evaluation,
)
from offshore_rag.evaluation.store import EvaluationStore, GoldenChunk, GoldenDocument, corpus_fingerprint
from offshore_rag.evaluation.thresholds import Thresholds
from offshore_rag.ingestion.manifest import ManifestEntry
from offshore_rag.ingestion.pdf import PageText
from offshore_rag.retrieval.models import ModelError
from offshore_rag.retrieval.search import CoverageError
from offshore_rag.retrieval.store import Coverage, EmbeddingConfig, StoredChunk, current_config
from tests.conftest import PgSchema, migrate_schema
from tests.support.search import COMPLETE, FakeModels, FakeStore
from tests.support.structure import FIXED, STRUCTURE

SHA = "a" * 64
URL, PANEL_URL = "https://x.test/a.pdf", "https://x.test/panel.pdf"
PANEL_SHA = "b" * 64
WORDS = [f"w{i:02d}" for i in range(40)]
PANEL_WORDS = [f"p{i:02d}" for i in range(20)]
# Chunk id -> (document, first word, one after the last). structure_aware lacks the words 30 to 39.
CHUNKS = {
    FIXED: {1: (1, 0, 10), 2: (1, 10, 20), 3: (1, 20, 30), 4: (1, 30, 40), 5: (2, 0, 20)},
    STRUCTURE: {11: (1, 0, 20), 12: (1, 20, 30), 13: (2, 0, 20)},
}


def _words_of(document: int) -> list[str]:
    return WORDS if document == 1 else PANEL_WORDS


class FakeCorpus(EvaluationStore):
    """Two documents of one page: a district report with 40 words and a panel report with 20."""

    def __init__(self, events: list[str]) -> None:
        self.events = events
        self.hashes = {URL: SHA, PANEL_URL: PANEL_SHA}
        self.extra_chunks: list[GoldenChunk] = []
        self.truncated: set[int] = set()

    @contextmanager
    def snapshot(self) -> Iterator[None]:
        self.events.append("begin")
        yield
        self.events.append("end")

    def document_hashes(self) -> dict[str, str]:
        self.events.append("hashes")
        return self.hashes

    def documents_with_hash(self, hashes: Collection[str]) -> list[GoldenDocument]:
        self.events.append("pages")
        documents = [
            GoldenDocument(1, URL, "district_report", SHA, (PageText(1, " ".join(WORDS), False),)),
            GoldenDocument(2, PANEL_URL, "panel_report", PANEL_SHA, (PageText(1, " ".join(PANEL_WORDS), False),)),
        ]
        return [d for d in documents if d.sha256 in hashes]

    def chunks(self, document_ids: Collection[int]) -> list[GoldenChunk]:
        self.events.append("golden chunks")
        found = [
            GoldenChunk(i, d, {1: URL, 2: PANEL_URL}[d], strategy, {}, i, 1, 1, " ".join(_words_of(d)[a:b]))
            for strategy, cuts in CHUNKS.items()
            for i, (d, a, b) in cuts.items()
        ]
        return [c for c in [*found, *self.extra_chunks] if c.document_id in document_ids]

    def truncated_chunk_ids(self, chunk_ids: Collection[int], config: EmbeddingConfig) -> set[int]:
        assert config == current_config()
        return self.truncated & set(chunk_ids)

    def strategy_params(self, strategies: Collection[str]) -> dict[str, list[Mapping[str, Any]]]:
        return {s: [{"of": s}] for s in strategies}


class FakeRankings(FakeStore):
    """A lexical ranking per strategy; the semantic one finds nothing. A chunk has the text of `CHUNKS`."""

    def __init__(self, rankings: Mapping[str, Sequence[int]]) -> None:
        super().__init__(semantic=())
        self.rankings = rankings
        self.coverages: dict[str, Coverage] = {}

    def coverage(self, strategy: str, config: EmbeddingConfig) -> Coverage:
        self._read(f"coverage {strategy}")
        return self.coverages.get(strategy, COMPLETE)

    def lexical_ranking(self, query: str, strategy: str, limit: int) -> list[int]:
        self.lexical = list(self.rankings[strategy])
        return super().lexical_ranking(query, strategy, limit)

    def chunks(self, chunk_ids: Sequence[int]) -> list[StoredChunk]:
        places = {i: cut for cuts in CHUNKS.values() for i, cut in cuts.items()}
        texts = {i: " ".join(_words_of(d)[a:b]) for i, (d, a, b) in places.items()}
        return [replace(c, text=texts[c.id], section="A LABEL") for c in super().chunks(chunk_ids)]


def _quote(first: int, last: int) -> Passage:
    return Passage(source_url=URL, sha256=SHA, page=1, text=" ".join(WORDS[first : last + 1]))


PANEL_QUOTE = Passage(source_url=PANEL_URL, sha256=PANEL_SHA, page=1, text="p03 p04")
GONE = Passage(source_url="https://x.test/gone.pdf", sha256=SHA, page=1, text="any words")


def _item(item_id: str, *passages: Passage) -> GoldenItem:
    return GoldenItem(id=item_id, question=f"Invented {item_id}?", passages=passages, unsupported=not passages)


# w01: chunk 1 / 11. w12: chunk 2 / 11. w35: chunk 4 / none.
ITEMS = (_item("first", _quote(1, 3)), _item("lost", _quote(35, 36)), _item("second", _quote(12, 13)))


@dataclass
class Lab:
    items: tuple[GoldenItem, ...] = ITEMS
    rankings: dict[str, Sequence[int]] = field(default_factory=lambda: {FIXED: [2, 1, 3], STRUCTURE: [12, 11]})
    settings: SearchSettings = field(default_factory=lambda: SearchSettings(rerank=True, candidates=50))
    level: float = 0.05
    manifest: list[ManifestEntry] = field(default_factory=lambda: [_entry(URL), _entry(PANEL_URL)])
    clock: Callable[[], float] = lambda: 0.0

    def __post_init__(self) -> None:
        self.store = FakeRankings(self.rankings)
        self.events = self.store.events
        self.corpus = FakeCorpus(self.events)
        self.models = FakeModels(self.events)

    def run(self) -> RetrievalEvaluation:
        inputs = EvaluationInputs(GoldenSet(self.items, "0" * 64), Thresholds(self.level, None), self.manifest)
        return run_retrieval_evaluation(
            self.corpus,
            self.store,
            inputs,
            self.settings,
            self.models.load_embedder,
            self.models.load_reranker,
            self.clock,
        )


def _entry(url: str, sha: str | None = None) -> ManifestEntry:
    return ManifestEntry("district_report", url, "https://x.test/list", sha256=sha)


# -- order of the checks ------------------------------------------------------------------------------------------
def test_ac_004_09_every_check_comes_before_the_models_and_each_model_is_loaded_once() -> None:
    """AC-004-09: one snapshot holds every read, and three questions in two strategies load each model once."""
    lab = Lab()

    lab.run()

    before = lab.events[: lab.events.index("load embedder")]
    assert before == [
        "begin", f"coverage {FIXED}", f"coverage {STRUCTURE}", "hashes", "pages", "golden chunks",
    ]  # fmt: skip
    rest = lab.events[len(before) :]
    assert rest[:2] == ["load embedder", "load reranker"]
    assert rest[2:-1] == ["embed query", "lexical", "semantic", "chunks", "rerank"] * 6
    assert rest[-1] == "end"


def _fatal(lab: Lab, error: type[Exception] = EvaluationError) -> str:
    with pytest.raises(error) as raised:
        lab.run()
    assert "Invented" not in str(raised.value), "a question is repeated"
    return str(raised.value)


@pytest.mark.parametrize("strategy", STRATEGIES)
def test_ac_004_09_one_chunk_without_an_embedding_is_fatal(strategy: str) -> None:
    """AC-004-09: `search` gives results with a warning here, but a metric over them would be wrong."""
    lab = Lab()
    lab.store.coverages[strategy] = replace(COMPLETE, missing_chunks=1, missing_documents=1)

    message = _fatal(lab)

    assert strategy in message and "1 of 100" in message and "`offshore-rag embed`" in message
    assert "load embedder" not in lab.events


def test_ac_004_09_a_strategy_that_cannot_be_searched_is_fatal() -> None:
    """AC-004-09: with the same check, and message, as `search`."""
    lab = Lab()
    lab.store.coverages[STRUCTURE] = replace(COMPLETE, chunks=0)

    message = _fatal(lab, CoverageError)

    assert STRUCTURE in message and "`offshore-rag rechunk`" in message
    assert "load embedder" not in lab.events


def _older_chunk(strategy: str) -> GoldenChunk:
    return GoldenChunk(99, 1, URL, strategy, {}, 9, 1, 1, "Text of an older version.")


def test_ac_004_09_a_chunk_that_is_not_in_its_pages_is_fatal() -> None:
    """AC-004-09: the message has the strategy, the document and the command that builds the chunks again."""
    lab = Lab()
    lab.corpus.extra_chunks = [_older_chunk(STRUCTURE)]

    message = _fatal(lab)

    assert STRUCTURE in message and URL in message and "`offshore-rag rechunk`" in message
    assert "load embedder" not in lab.events


def test_ac_004_09_the_chunks_of_a_strategy_that_is_not_measured_do_not_matter() -> None:
    lab = Lab()
    lab.corpus.extra_chunks = [_older_chunk("another_strategy")]

    assert set(lab.run().strategies) == set(STRATEGIES)


# -- items that do not match --------------------------------------------------------------------------------------
def test_ac_004_03_an_item_that_does_not_match_is_left_out_of_both_strategies() -> None:
    lab = Lab(items=(*ITEMS, _item("wrong", _quote(1, 2), GONE)))

    result = lab.run()

    assert [(m.item_id, m.passage, m.cause) for m in result.left_out] == [("wrong", 2, "document_not_stored")]
    for strategy in STRATEGIES:
        assert [q.item_id for q in result.strategies[strategy].questions] == ["first", "lost", "second"]
        assert result.strategies[strategy].metrics["recall_at_10"].questions == 3


def test_ac_004_03_no_item_left_is_fatal() -> None:
    lab = Lab(items=(_item("wrong", GONE), _item("unsupported")))

    message = _fatal(lab)

    assert "wrong" in message and "document_not_stored" in message and GONE.source_url in message
    assert "load embedder" not in lab.events


# -- failures while running ---------------------------------------------------------------------------------------
@pytest.mark.parametrize(("event", "stage"), [("embed query", "embedding"), ("rerank", "reranking")])
def test_ac_004_09_a_model_failure_names_the_item_and_not_the_question(event: str, stage: str) -> None:
    lab = Lab()
    lab.models.fails = event

    message = _fatal(lab)

    assert "item first" in message and f"the {stage} model org/m failed" in message


def test_ac_004_09_a_model_that_does_not_load_is_fatal() -> None:
    lab = Lab()
    lab.models.fails = "load reranker"

    assert "org/m" in _fatal(lab, ModelError)
    assert "embed query" not in lab.events


def test_ac_004_09_a_database_error_names_the_item_and_not_the_question() -> None:
    lab = Lab()

    def fail_on_the_second_question(name: str) -> None:
        if name == "semantic" and lab.events.count(name) == 3:
            raise psycopg.OperationalError("the connection\nwas lost")

    lab.store.on_read = fail_on_the_second_question

    message = _fatal(lab)

    assert "item lost" in message and "database error" in message and "the connection was lost" in message


# -- what is measured ---------------------------------------------------------------------------------------------
def test_ac_004_04_ranks_metrics_and_comparison() -> None:
    """AC-004-04, AC-004-06: fixed_words gives chunks 2, 1, 3 and structure_aware 12, 11 for every question."""
    result = Lab().run()

    fixed, structure = (result.strategies[s] for s in STRATEGIES)
    assert [q.found_ranks for q in fixed.questions] == [(2,), (None,), (1,)]
    assert [q.found_ranks for q in structure.questions] == [(2,), (None,), (2,)]
    assert fixed.metrics["mrr_at_10"].mean == Fraction(1, 2)
    assert structure.metrics["mrr_at_10"].mean == Fraction(1, 3)
    assert set(fixed.recall_at_10_by_stage) == {"lexical", "semantic", "fused", "reranked"}
    assert fixed.recall_at_10_by_stage["semantic"].mean == 0
    assert [(q.item_id, m.cause) for q in fixed.questions for m in q.missed] == [("lost", "not_a_candidate")]
    assert [(q.item_id, m.cause) for q in structure.questions for m in q.missed] == [("lost", "in_no_chunk")]


def test_ac_004_06_the_comparison_counts_the_questions_where_each_one_did_better() -> None:
    """AC-004-06: `fixed_words` returns the chunk of "lost" and not the one of "first" or "second"."""
    lab = Lab(items=(*ITEMS, _item("both", _quote(22, 23))), rankings={FIXED: [4, 3], STRUCTURE: [12, 11]})

    comparison = lab.run().comparison

    assert list(comparison) == ["recall_at_equal_text", "recall_at_10"]
    for value in comparison.values():
        assert (value.fixed_words_better, value.structure_aware_better) == (1, 2)
        assert value.estimate.mean == Fraction(1, 4)  # (+1 - 1 + 1 + 0) / 4
        assert (value.p_value, value.significant) == (1, False)


@pytest.mark.parametrize(("level", "significant"), [(0.5, False), (0.6, True)])
def test_ac_004_06_significant_only_below_the_level(level: float, significant: bool) -> None:
    """AC-004-06: two differences of +1 give p = 2/4, which is not below a level of 0.5."""
    lab = Lab(items=(ITEMS[0], ITEMS[2]), rankings={FIXED: [3], STRUCTURE: [11]}, level=level)

    value = lab.run().comparison["recall_at_10"]

    assert (value.p_value, value.significant) == (Fraction(1, 2), significant)


def test_ac_004_04_recall_by_document_type_has_only_the_types_with_questions() -> None:
    items = (*ITEMS, _item("panel", PANEL_QUOTE), _item("mixed", _quote(1, 2), PANEL_QUOTE))

    by_type = Lab(items=items).run().strategies[FIXED].recall_at_10_by_doc_type

    assert [(name, value.mean, value.questions) for name, value in by_type.items()] == [
        ("panel_report", 0, 1),
        ("district_report", Fraction(2, 3), 3),
        ("several", Fraction(1, 2), 1),
    ]


def test_ac_004_06_and_07_words_of_the_first_results() -> None:
    """AC-004-06, AC-004-07: the words are those of the text, without the section label. The results of
    `structure_aware` have 10 and 20 words, and at 18 or fewer a result is short."""
    result = Lab().run().strategies[STRUCTURE]

    assert result.median_words_first_10 == 30
    assert result.short_result_share == Fraction(1, 2)
    assert result.ran_out_of_results == 3


def test_ac_004_07_a_miss_says_whether_its_chunk_was_embedded_in_part() -> None:
    lab = Lab()
    lab.corpus.truncated = {4}

    result = lab.run()

    assert [m.embedded_in_part for q in result.strategies[FIXED].questions for m in q.missed] == [True]
    assert [m.embedded_in_part for q in result.strategies[STRUCTURE].questions for m in q.missed] == [False]


def test_ac_004_07_without_reranking_no_model_is_loaded_for_it() -> None:
    lab = Lab(settings=SearchSettings(rerank=False, candidates=50))

    result = lab.run()

    assert "load reranker" not in lab.events and "rerank" not in lab.events
    assert result.reranker is None
    assert set(result.strategies[FIXED].recall_at_10_by_stage) == {"lexical", "semantic", "fused"}
    assert "reranking" not in result.strategies[FIXED].durations_ms


@pytest.mark.parametrize(("candidates", "limit"), [(50, 50), (3, 10)])
def test_ac_004_04_as_many_candidates_as_search_uses(candidates: int, limit: int) -> None:
    """AC-004-04: max(SEARCH_CANDIDATES, 10), the default limit of `search`."""
    lab = Lab(settings=SearchSettings(rerank=True, candidates=candidates))

    lab.run()

    assert set(lab.store.limits) == {limit}


def test_ac_004_08_questions_without_support_are_only_counted() -> None:
    lab = Lab(items=(*ITEMS, _item("unsupported")))

    result = lab.run()

    assert result.unsupported == 1
    assert result.strategies == Lab().run().strategies and result.comparison == Lab().run().comparison
    assert lab.events.count("embed query") == 2 * len(ITEMS)


def test_ac_004_10_differences_between_manifest_and_corpus() -> None:
    """AC-004-10: a document stored with another hash is only in the first list."""
    lab = Lab(manifest=[_entry(URL, "c" * 64), _entry("https://x.test/not-stored.pdf")])

    corpus = lab.run().corpus

    assert corpus.documents == 2
    assert corpus.manifest_not_stored == [URL, "https://x.test/not-stored.pdf"]
    assert corpus.stored_not_in_manifest == [PANEL_URL]
    assert corpus.strategies == {s: [{"of": s}] for s in STRATEGIES}


def test_ac_004_10_the_time_of_a_stage_adds_up_over_the_questions() -> None:
    """AC-004-10: the clock moves one second at each reading, so a stage takes one second per question."""
    ticks = itertools.count()

    result = Lab(clock=lambda: float(next(ticks))).run()

    stages = ("query_embedding", "lexical", "semantic", "fusion", "reranking")
    for strategy in STRATEGIES:
        assert result.strategies[strategy].durations_ms == dict.fromkeys(stages, 3000.0)
    assert result.duration_ms > 2 * 5 * 3000.0


def test_ac_004_10_the_log_has_counts_and_durations_only() -> None:
    with capture_logs() as logs:
        Lab(items=(*ITEMS, _item("wrong", GONE), _item("unsupported"))).run()

    [event] = logs
    assert event["event"] == "evaluation.completed"
    assert (event["items"], event["evaluated"], event["left_out"], event["unsupported"]) == (5, 3, 1, 1)
    assert set(event["durations_ms"]) == {"total", *STRATEGIES}
    assert "Invented" not in str(event)


def test_ac_004_03_the_check_reads_the_corpus_in_one_snapshot() -> None:
    events: list[str] = []

    run_check(FakeCorpus(events), GoldenSet(ITEMS, "0" * 64))

    assert events == ["begin", "hashes", "pages", "end"]


# -- the input files ----------------------------------------------------------------------------------------------
@dataclass
class InputFiles:
    root: Path

    def __post_init__(self) -> None:
        self.write("golden/one.toml", _toml("one"))
        self.write("thresholds.toml", "[significance]\nlevel = 0.05\n")
        self.write(
            "manifest.jsonl", f'{{"doc_type": "district_report", "source_url": "{URL}", "listing_url": "{URL}"}}\n'
        )

    def write(self, name: str, text: str) -> None:
        path = self.root / name
        path.parent.mkdir(exist_ok=True)
        path.write_text(text, encoding="utf-8")

    def load(self) -> EvaluationInputs:
        return load_inputs(
            golden=self.root / "golden",
            candidates=self.root / "candidates",
            thresholds=self.root / "thresholds.toml",
            manifest=self.root / "manifest.jsonl",
        )

    def fatal(self) -> str:
        with pytest.raises(EvaluationError) as raised:
            self.load()
        return str(raised.value)


def _toml(item_id: str, *, supported: bool = True) -> str:
    text = f'id = "{item_id}"\nquestion = "Invented {item_id}?"\nreviewed_by = "Curator"\nreviewed_at = 2027-01-10\n'
    if not supported:
        return text + "unsupported = true\n"
    return text + f'[[passages]]\nsource_url = "{URL}"\nsha256 = "{SHA}"\npage = 1\ntext = "w01 w02"\n'


@pytest.fixture
def files(tmp_path: Path) -> InputFiles:
    return InputFiles(tmp_path)


def test_ac_004_02_the_three_files_are_loaded(files: InputFiles) -> None:
    inputs = files.load()

    assert [(i.id, i.reviewed_at) for i in inputs.golden.items] == [("one", date(2027, 1, 10))]
    assert inputs.thresholds.level == 0.05
    assert [e.source_url for e in inputs.manifest] == [URL]


@pytest.mark.parametrize("state", ["missing", "empty"])
@pytest.mark.parametrize("candidates", [True, False])
def test_ac_004_02_without_golden_items_the_message_is_about_the_candidates(
    files: InputFiles, state: str, candidates: bool
) -> None:
    """AC-004-02: candidates are named only when they exist, and they are not used."""
    (files.root / "golden" / "one.toml").unlink()
    if state == "missing":
        (files.root / "golden").rmdir()
    if candidates:
        files.write("candidates/two.toml", _toml("two"))

    message = files.fatal()

    assert str(files.root / "golden") in message
    assert ("a person has to review" in message and str(files.root / "candidates") in message) is candidates


def test_ac_004_02_a_malformed_golden_set_is_not_about_the_candidates(files: InputFiles) -> None:
    files.write("candidates/two.toml", _toml("two"))
    files.write("golden/three.toml", _toml("three").replace("page = 1", "page = 0"))

    message = files.fatal()

    assert "three.toml" in message and "page" in message and "candidates" not in message


def test_ac_004_08_a_set_with_only_questions_without_support_is_fatal(files: InputFiles) -> None:
    files.write("golden/one.toml", _toml("one", supported=False))

    assert "nothing to measure" in files.fatal()


@pytest.mark.parametrize(
    ("name", "text", "named"),
    [
        ("thresholds.toml", "[significance]\n", ("thresholds.toml", "level")),
        ("manifest.jsonl", "{not json\n", ("manifest.jsonl", "line 1", "offshore-rag build-manifest")),
    ],
)
def test_ac_004_09_unusable_files_are_fatal(files: InputFiles, name: str, text: str, named: tuple[str, ...]) -> None:
    files.write(name, text)

    message = files.fatal()

    assert all(part in message for part in named), message


# -- store --------------------------------------------------------------------------------------------------------
def test_ac_004_10_the_fingerprint_is_of_the_urls_and_hashes_in_any_order() -> None:
    corpus = {URL: SHA, PANEL_URL: PANEL_SHA}

    assert corpus_fingerprint(corpus) == corpus_fingerprint(dict(reversed(corpus.items())))
    assert corpus_fingerprint({**corpus, URL: "c" * 64}) != corpus_fingerprint(corpus)
    assert corpus_fingerprint({URL: SHA}) != corpus_fingerprint(corpus)


@pytest.mark.integration
def test_the_store_reads_parameters_truncated_chunks_and_one_snapshot(postgres: PgSchema) -> None:
    migrate_schema(postgres)
    document_id = postgres.scalar(
        "INSERT INTO documents (source_url, doc_type, listing_url, sha256, retrieved_at, raw_path, page_count, "
        "image_only) VALUES (%s, 'panel_report', %s, %s, now(), 'raw/x.pdf', 1, false) RETURNING id",
        (URL, URL, SHA),
    )
    config = replace(current_config(), dimension=1)
    configs = [
        postgres.scalar(
            "INSERT INTO embedding_configs (model, revision, text_form, dimension) VALUES (%s, %s, %s, 1) RETURNING id",
            (model, config.revision, config.text_form),
        )
        for model in (config.model, "org/previous")
    ]
    ids = []
    for ordinal, (strategy, params, truncated_in) in enumerate(
        (
            (FIXED, '{"size": 6}', configs[0]),
            (FIXED, '{"size": 6}', configs[1]),
            (FIXED, '{"size": 5}', None),
            (STRUCTURE, '{"version": 1}', configs[0]),
            ("another_strategy", "{}", None),
        )
    ):
        chunk_id = postgres.scalar(
            "INSERT INTO chunks (document_id, chunker, chunker_params, ordinal, page_start, page_end, text, "
            "char_count, word_count) VALUES (%s, %s, %s::jsonb, %s, 1, 1, 'a b', 3, 2) RETURNING id",
            (document_id, strategy, params, ordinal),
        )
        ids.append(chunk_id)
        for config_id in configs:
            postgres.conn.execute(
                "INSERT INTO chunk_embeddings (chunk_id, config_id, embedding, truncated) "
                "VALUES (%s, %s, '[1]'::public.vector, %s)",
                (chunk_id, config_id, config_id == truncated_in),
            )
    store = EvaluationStore(postgres.conn)

    assert store.strategy_params(STRATEGIES) == {FIXED: [{"size": 5}, {"size": 6}], STRUCTURE: [{"version": 1}]}
    assert store.truncated_chunk_ids(ids, config) == {ids[0], ids[3]}
    assert store.truncated_chunk_ids(ids[1:3], config) == set()
    with store.snapshot(), psycopg.connect(postgres.url, autocommit=True) as other:
        assert store.document_hashes() == {URL: SHA}
        other.execute("DELETE FROM documents")
        assert store.document_hashes() == {URL: SHA}
    assert store.document_hashes() == {}
