"""Helpers for the retrieval evaluation acceptance tests (spec 004); fixtures live in tests/evaluation/conftest.py.

`EvalEnv` is the environment of spec 003 plus the files the evaluation reads (golden set, candidates, thresholds and
manifest, all in the temporary working directory) and documents stored **with their pages** and with cuts chosen by
the test for each strategy.

How the tests fix a ranking, so that the expected figures can be worked out by hand:
- A question that shares no word with the chunks has an empty lexical ranking, and one without concept words is at the
  same distance from every chunk. Ties are broken by chunk id (AC-003-06), so the fusion order is the insertion order.
- The reranker double puts the chunks that hold `models.preferred[0]`, `[1]`, … first, whatever the question is.

All the questions are invented and are about the invented documents or the committed fixtures.
"""

from __future__ import annotations

import datetime
import json
import re
from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import pytest

from tests.support.ingest import EXIT_FATAL, EXIT_OK, CliRun, assert_exit, norm_ws, sha256
from tests.support.models import (
    EMBEDDING,
    RERANKING,
    EmbedderDouble,
    ModelDoubles,
    RerankerDouble,
    model_error,
)
from tests.support.retrieval import Connection, RetrievalEnv, closed_connection, doc_url, numbers
from tests.support.structure import FIXED, NOT_RECOGNIZED, STRUCTURE

STRATEGIES = (FIXED, STRUCTURE)
PARAMS = {FIXED: {"size": 250, "overlap": 40}, STRUCTURE: {"size_cap": 250, "version": 1}}
QUESTION_PREFIX = "Invented question"  # starts every question, so a leaked one is easy to find
EARLIER_REPORT = "retrieval-eval-20200101T000000Z.json"

Item = dict[str, Any]
Cut = tuple[int, int]  # first word and the one after the last, counted over all the pages of the document


# -- item files ------------------------------------------------------------------------------------------------------
def _toml_value(value: Any) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, datetime.date):
        return value.isoformat()
    if isinstance(value, str):
        return json.dumps(value, ensure_ascii=False)  # a JSON string is a valid TOML basic string
    return repr(value)


def toml_text(item: Mapping[str, Any]) -> str:
    """The item in the format of plan.md#Golden files."""
    lines = [f"{k} = {_toml_value(v)}" for k, v in item.items() if k != "passages"]
    for passage in item.get("passages", ()):
        lines += ["", "[[passages]]", *(f"{k} = {_toml_value(v)}" for k, v in passage.items())]
    return "\n".join(lines) + "\n"


def make_item(item_id: str, *passages: Mapping[str, Any], question: str | None = None, **fields: Any) -> Item:
    """A well-formed candidate. Without passages it needs `unsupported=True`."""
    item: Item = {"id": item_id, "question": question or f"{QUESTION_PREFIX} {item_id}: which remark is made there?"}
    item.update(fields)
    if passages:
        item["passages"] = [dict(p) for p in passages]
    return item


def unsupported(item_id: str) -> Item:
    return make_item(item_id, unsupported=True)


def reviewed(item: Mapping[str, Any]) -> Item:
    return {**item, "reviewed_by": "Test Curator", "reviewed_at": datetime.date(2027, 1, 10)}


def made_up_passage(n: int = 1) -> dict[str, Any]:
    """A well-formed passage of a document that is not stored, for tests that never reach the database."""
    return {
        "source_url": doc_url(f"made-up-{n}"),
        "sha256": sha256(f"made-up-{n}".encode()),
        "page": 1,
        "text": f"The made-up remark number {n}.",
    }


# -- environment -----------------------------------------------------------------------------------------------------
@dataclass
class EvalEnv(RetrievalEnv):
    root: Path = field(default_factory=Path)  # the working directory

    @classmethod
    def wrap(cls, base: RetrievalEnv, root: Path) -> EvalEnv:
        return cls(base.models, base.monkeypatch, pg=base.pg, source=base.source, root=root)

    # -- files the evaluation reads ------------------------------------------------------------------------------
    @property
    def golden_dir(self) -> Path:
        return self.root / "eval" / "golden"

    @property
    def candidates_dir(self) -> Path:
        return self.root / "eval" / "candidates"

    @property
    def thresholds_path(self) -> Path:
        return self.root / "eval" / "thresholds.toml"

    @property
    def manifest_path(self) -> Path:
        return self.root / "corpus" / "manifest.jsonl"

    def write_files(self, directory: Path, files: Mapping[str, Item | str]) -> None:
        """One file per item, by file name without extension. A string is written as it is."""
        directory.mkdir(parents=True, exist_ok=True)
        for stem, content in files.items():
            text = content if isinstance(content, str) else toml_text(content)
            (directory / f"{stem}.toml").write_text(text, encoding="utf-8", newline="\n")

    def write_golden(self, *items: Item) -> None:
        """The golden set is exactly these items, reviewed."""
        for old in self.golden_dir.glob("*.toml"):
            old.unlink()
        self.write_files(self.golden_dir, {i["id"]: reviewed(i) for i in items})

    def write_candidates(self, *items: Item) -> None:
        self.write_files(self.candidates_dir, {i["id"]: i for i in items})

    def write_thresholds(self, *, level: float = 0.05, recall_at_10: float | None = None) -> None:
        text = f"[significance]\nlevel = {level}\n"
        if recall_at_10 is not None:
            text += f"\n[retrieval.{FIXED}]\nrecall_at_10 = {recall_at_10}\n"
        self.write_thresholds_text(text)

    def write_thresholds_text(self, text: str) -> None:
        self.thresholds_path.parent.mkdir(parents=True, exist_ok=True)
        self.thresholds_path.write_text(text, encoding="utf-8", newline="\n")

    def write_manifest(self, entries: Iterable[Mapping[str, Any]] | None = None) -> None:
        """In the format of plan 001 #Manifest format. By default, every stored document without its hash."""
        if entries is None:
            entries = [
                manifest_entry(url, doc_type)
                for url, doc_type in self.db.rows("SELECT source_url, doc_type FROM documents")
            ]
        self.manifest_path.parent.mkdir(parents=True, exist_ok=True)
        self.manifest_path.write_bytes(manifest_bytes(entries))

    def write_valid_inputs(self) -> None:
        """Golden set, thresholds and manifest that are all well formed, about documents that are not stored."""
        self.write_golden(make_item("made-up-1", made_up_passage(1)), make_item("made-up-2", made_up_passage(2)))
        self.write_thresholds()
        self.write_manifest([manifest_entry(doc_url("made-up-1"))])

    def ready(self, *items: Item, level: float = 0.05, recall_at_10: float | None = None) -> None:
        """Everything the evaluation needs: golden set, thresholds, manifest and embeddings of every stored chunk."""
        self.write_golden(*items)
        self.write_thresholds(level=level, recall_at_10=recall_at_10)
        self.write_manifest()
        assert_exit(self.embed(), EXIT_OK)

    def unreachable_database(self) -> Connection:
        connection = closed_connection()
        self.setenv("DATABASE_URL", connection.url)
        return connection

    def files(self) -> dict[str, bytes]:
        """Every file of the working directory."""
        return {p.relative_to(self.root).as_posix(): p.read_bytes() for p in self.root.rglob("*") if p.is_file()}

    # -- corpus --------------------------------------------------------------------------------------------------
    def add_report(
        self,
        name: str,
        pages: Sequence[str],
        cuts: Mapping[str, Sequence[Cut]] | None = None,
        *,
        doc_type: str = "district_report",
        sha: str | None = None,
    ) -> dict[str, list[int]]:
        """Store a document with its pages, and one chunk per cut; returns the chunk ids of each strategy."""
        document_id = self.db.scalar(
            "INSERT INTO documents (source_url, doc_type, listing_url, sha256, retrieved_at, raw_path, page_count, "
            "image_only) VALUES (%s, %s, 'https://reports.example.test/list', %s, now(), %s, %s, false) RETURNING id",
            (doc_url(name), doc_type, sha or sha256(name.encode()), f"raw/{name}.pdf", len(pages)),
        )
        for number, text in enumerate(pages, start=1):
            self.db.conn.execute(
                "INSERT INTO pages (document_id, page_number, text, char_count, image_only) VALUES (%s, %s, %s, %s, false)",
                (document_id, number, text, len(text)),
            )
        stream = [(number, word) for number, text in enumerate(pages, start=1) for word in text.split()]
        return {
            strategy: [self._add_chunk(document_id, strategy, i, stream[a:b]) for i, (a, b) in enumerate(spans)]
            for strategy, spans in (cuts or {}).items()
        }

    def _add_chunk(self, document_id: int, strategy: str, ordinal: int, run: Sequence[tuple[int, str]]) -> int:
        text = " ".join(word for _, word in run)
        chunk_id = self.db.scalar(
            "INSERT INTO chunks (document_id, chunker, chunker_params, ordinal, page_start, page_end, text, "
            "char_count, word_count, section) VALUES (%s, %s, %s::jsonb, %s, %s, %s, %s, %s, %s, %s) RETURNING id",
            (
                document_id,
                strategy,
                json.dumps(PARAMS[strategy]),
                ordinal,
                run[0][0],
                run[-1][0],
                text,
                len(text),
                len(run),
                NOT_RECOGNIZED if strategy == STRUCTURE else None,  # a marker label: it is not searchable
            ),
        )
        return int(chunk_id)

    # -- running -------------------------------------------------------------------------------------------------
    def check(self, *args: str) -> CliRun:
        return self.run("eval", "check", *args)

    def report_files(self) -> dict[str, bytes]:
        directory = self.root / "data" / "reports"
        return {p.name: p.read_bytes() for p in directory.glob("*")} if directory.exists() else {}

    def evaluate(self, code: int = EXIT_OK) -> tuple[CliRun, dict[str, Any]]:
        """Run the evaluation; returns the run and the only report it wrote."""
        before = self.report_files()
        run = self.run("eval", "retrieval")
        assert_exit(run, code)
        after = self.report_files()
        new = sorted(set(after) - set(before))
        assert len(new) == 1, f"expected one new report, found {new}\n{run.describe()}"
        assert re.fullmatch(r"retrieval-eval-.+\.json", new[0]), new[0]
        assert {name: after[name] for name in before} == before, "earlier reports are never changed"
        report = json.loads(after[new[0]].decode("utf-8"))
        assert isinstance(report, dict)
        return run, report

    def evaluate_fatal(self) -> CliRun:
        """Run an evaluation that must end with the fatal code, without a report and with the earlier one intact."""
        directory = self.root / "data" / "reports"
        directory.mkdir(parents=True, exist_ok=True)
        (directory / EARLIER_REPORT).write_bytes(b'{"an earlier": "report"}\n')
        before = self.report_files()
        run = self.run("eval", "retrieval")
        assert_exit(run, EXIT_FATAL)
        assert self.report_files() == before, f"a fatal evaluation writes no report\n{run.describe()}"
        return run


def manifest_entry(url: str, doc_type: str = "district_report", sha: str | None = None) -> dict[str, Any]:
    return {
        "doc_type": doc_type,
        "listing_url": "https://reports.example.test/list",
        "sha256": sha,
        "source_url": url,
        "title": f"Informe «{url.rsplit('/', 1)[-1]}» – 1",  # not ASCII: the file is written in UTF-8
    }


def manifest_bytes(entries: Iterable[Mapping[str, Any]]) -> bytes:
    ordered = sorted(entries, key=lambda e: str(e.get("source_url", "")))
    return "".join(json.dumps(e, sort_keys=True, ensure_ascii=False) + "\n" for e in ordered).encode("utf-8")


def quote(name: str, page: int, text: str, *, sha: str | None = None) -> dict[str, Any]:
    """A passage of a document stored with `add_report`."""
    return {"source_url": doc_url(name), "sha256": sha or sha256(name.encode()), "page": page, "text": text}


def filler(tag: str, count: int) -> list[str]:
    """Words that are in no other text and mean nothing to the doubles."""
    return [f"{tag}w{i:04d}" for i in range(count)]


def page_cuts(pages: Sequence[str], *groups: Sequence[int]) -> list[Cut]:
    """One cut per group of consecutive pages (numbered from 1), each with the whole pages."""
    ends = [0]
    for text in pages:
        ends.append(ends[-1] + len(text.split()))
    return [(ends[g[0] - 1], ends[g[-1]]) for g in groups]


# -- corpus "ladder": one page per rank ------------------------------------------------------------------------------
_LADDER_DOCS = (  # name, document type, the rank of each page
    ("ladder-alert", "safety_alert", (12, 11)),
    ("ladder-panel", "panel_report", (10, 9, 8, 7)),
    ("ladder-district", "district_report", (6, 5, 4, 3, 2, 1)),
)
NOWHERE = 0  # the last page of the district report, which no chunk of either strategy holds


def _ladder_page(rank: int) -> str:
    return " ".join([f"mark{rank:02d}", *filler(f"step{rank:02d}", 19)])


def add_ladder(ev: EvalEnv) -> None:
    """Twelve pages of 20 words, in three documents.

    - `fixed_words`: one chunk per page. After reranking, page n is the n-th result. The fusion order is the reverse,
      because page 12 is inserted first.
    - `structure_aware`: one chunk for each pair of pages (12+11, 10+9, … 2+1), which takes the better marker of the
      two. Page n is therefore in the result number ceil(n / 2).
    """
    for name, doc_type, ranks in _LADDER_DOCS:
        pages = [_ladder_page(r) for r in ranks]
        singles = [(i,) for i in range(1, len(ranks) + 1)]
        pairs = [(i, i + 1) for i in range(1, len(ranks), 2)]
        cuts = {FIXED: page_cuts(pages, *singles), STRUCTURE: page_cuts(pages, *pairs)}
        if name == "ladder-district":
            pages.append(_ladder_page(NOWHERE))
        ev.add_report(name, pages, cuts, doc_type=doc_type)
    ev.models.preferred = tuple(f"mark{r:02d}" for r in range(1, 13))


def step(rank: int) -> dict[str, Any]:
    """Ten words from the page of the ladder with that rank in `fixed_words`; `NOWHERE` is in no chunk."""
    text = " ".join(_ladder_page(rank).split()[5:15])
    if rank == NOWHERE:
        return quote("ladder-district", 7, text)
    for name, _, ranks in _LADDER_DOCS:
        if rank in ranks:
            return quote(name, ranks.index(rank) + 1, text)
    raise AssertionError(f"the ladder has no page for rank {rank}")


# -- corpus "two searches": what only one search finds ---------------------------------------------------------------
TWO_SEARCHES_CANDIDATES = 12
_TWO_SEARCHES_PAGES = [f"{kind}{i:02d}" for i in range(1, 13) for kind in ("lex", "sem")] + ["far01", "far02", "out01"]
_TWO_SEARCHES_WORDS = {"lex03": 17, "sem03": 18, "lex04": 19, "far01": 40}  # the others have 24 words


def _two_searches_page(label: str) -> str:
    kind = {"lex": ["turnbuckle"], "sem": ["ignited"]}.get(label[:3], [])
    size = _TWO_SEARCHES_WORDS.get(label, 24)
    return " ".join([f"{label}mark", *kind, *filler(label, size - 1 - len(kind))])


def add_two_searches(ev: EvalEnv, *, without: Mapping[str, Sequence[str]] | None = None) -> dict[str, dict[str, int]]:
    """27 pages, one chunk per page in both strategies, except `out01`, which is in no chunk.

    For the questions of `about_two_searches`, with 12 candidates:
    - lexical ranking: lex01 … lex12 (they share the word "turnbuckle" with the question; ties by id);
    - semantic ranking: sem01 … sem12 ("ignited" is close to "flames"; ties by id). far01 and far02 are 13th or later;
    - fusion: lex01, sem01, lex02, sem02 … up to lex06, sem06. The chunks numbered 07 to 12 are cut;
    - reranking puts lex06 and sem06 first, so the results are lex06, sem06, lex01, sem01 … lex04, sem04 (tenth),
      lex05, sem05 (twelfth).
    `without` leaves out the chunks of some pages in a strategy. Returns the chunk id of each page, by strategy.
    """
    pages = [_two_searches_page(label) for label in _TWO_SEARCHES_PAGES]
    kept = {
        s: [n for n in _TWO_SEARCHES_PAGES if n != "out01" and n not in (without or {}).get(s, ())] for s in STRATEGIES
    }
    cuts = {
        s: page_cuts(pages, *((_TWO_SEARCHES_PAGES.index(label) + 1,) for label in labels))
        for s, labels in kept.items()
    }
    ids = ev.add_report("two-searches", pages, cuts)
    ev.setenv("SEARCH_CANDIDATES", TWO_SEARCHES_CANDIDATES)
    ev.models.preferred = ("lex06mark", "sem06mark")
    ev.models.input_limit = 30  # words: only far01 is longer
    return {s: dict(zip(kept[s], ids[s], strict=True)) for s in STRATEGIES}


def from_page(label: str) -> dict[str, Any]:
    text = " ".join(_two_searches_page(label).split()[3:13])
    return quote("two-searches", _TWO_SEARCHES_PAGES.index(label) + 1, text)


def about_two_searches(item_id: str, *labels: str) -> Item:
    """A question whose words "turnbuckle" and "flames" reach the two halves of the corpus."""
    question = f"{QUESTION_PREFIX} {item_id}: did the flames reach the turnbuckle?"
    return make_item(item_id, *(from_page(label) for label in labels), question=question)


# -- reading the report ----------------------------------------------------------------------------------------------
METRICS = ("recall_at_5", "recall_at_10", "mrr_at_10", "recall_at_equal_text")
APPROX = 1e-4  # the report may round its figures


def close(value: float) -> Any:
    return pytest.approx(value, abs=APPROX)


def metric(report: Mapping[str, Any], strategy: str, name: str) -> dict[str, Any]:
    found = report["strategies"][strategy]["metrics"]
    assert name in found, f"{strategy} has no {name}: {sorted(found)}"
    result = found[name]
    assert isinstance(result, dict)
    return result


def assert_metric(value: Mapping[str, Any], mean: float, questions: int, label: str = "") -> None:
    assert value["mean"] == close(mean), f"{label}: {value}"
    assert value["questions"] == questions, f"{label}: {value}"
    assert value["low"] - APPROX <= value["mean"] <= value["high"] + APPROX, f"{label}: {value}"


def by_stage(report: Mapping[str, Any], strategy: str) -> dict[str, dict[str, Any]]:
    """recall@10 of each stage. The plan fixes the four stages but not how their keys end (`fused` or `fusion`)."""
    names = {"lex": "lexical", "sem": "semantic", "fus": "fusion", "rerank": "reranking"}
    found = {}
    for key, value in report["strategies"][strategy]["recall_at_10_by_stage"].items():
        [stage] = [name for prefix, name in names.items() if key.startswith(prefix)]
        found[stage] = value
    return found


def ranks(report: Mapping[str, Any], strategy: str) -> dict[str, list[int | None]]:
    return {q["id"]: q["found_ranks"] for q in report["strategies"][strategy]["questions"]}


def missed(report: Mapping[str, Any], strategy: str) -> dict[tuple[str, int], tuple[str, bool]]:
    """(item id, number of its passage) → (cause, embedded in part)."""
    rows = report["strategies"][strategy]["missed"]
    found = {(r["id"], r["passage"]): (r["cause"], r["embedded_in_part"]) for r in rows}
    assert len(found) == len(rows), f"a passage is listed twice: {rows}"
    return found


def intervals(value: Any, path: str = "") -> Iterator[tuple[str, dict[str, Any]]]:
    """Every figure of a report that has an interval, with its path."""
    if isinstance(value, dict):
        if {"low", "high"} <= set(value):
            yield path, value
        for key, child in value.items():
            yield from intervals(child, f"{path}/{key}")


def without_times(value: Any) -> Any:
    """The report without its date and its durations, the only fields that may change (AC-004-10)."""
    if isinstance(value, dict):
        return {
            k: without_times(v)
            for k, v in value.items()
            if k != "generated_at" and "duration" not in k and not k.endswith("_ms")
        }
    return [without_times(v) for v in value] if isinstance(value, list) else value


# -- reading the summary ---------------------------------------------------------------------------------------------
def assert_shows(text: str, value: float) -> None:
    """The text has this figure, as a fraction with two decimals or more, or as a percentage."""
    shown = [float(x) for x in re.findall(r"\d+(?:\.\d+)?", text)]
    assert any(abs(x - value) <= 0.00501 or abs(x - 100 * value) <= 0.501 for x in shown), (
        f"{value:.4f} is not shown in:\n{text}"
    )


def numbers_about(text: str, pattern: str) -> set[int]:
    """The whole numbers in the lines about something. The plan does not fix the layout of the summaries."""
    lines = [line for line in text.splitlines() if re.search(pattern, line, re.IGNORECASE)]
    assert lines, f"no line about {pattern!r} in:\n{text}"
    return {n for line in lines for n in numbers(line)}


_CAUSES = {
    "document_not_stored": r"not[ _]stored",
    "hash_mismatch": r"\bhash",
    "passage_not_on_page": r"not[ _]on[ _](that |the |this )?page",
}


def assert_lists_mismatch(run: CliRun, item_id: str, url: str, cause: str) -> None:
    """The output lists the item with its URL and its cause, close together."""
    lines = run.output.splitlines()
    starts = [i for i, line in enumerate(lines) if re.search(rf"(?<![\w-]){re.escape(item_id)}(?![\w-])", line)]
    assert starts, f"{item_id} is not listed\n{run.describe()}"
    blocks = ["\n".join(lines[i : i + 3]) for i in starts]
    assert any(url in b and re.search(_CAUSES[cause], b, re.IGNORECASE) for b in blocks), (
        f"{item_id} is not listed with {url} and {cause}\n{run.describe()}"
    )


def assert_no_question(text: str) -> None:
    assert QUESTION_PREFIX.lower() not in norm_ws(text).lower(), f"a question is repeated in:\n{text}"


def assert_never_says_equal(text: str) -> None:
    """AC-004-06: a difference that was not shown is not equality of the strategies. A sentence that denies it, or
    that is about something else ("all the scores are equal"), is fine."""
    subject = r"\b(strategies|both|they|structure_aware|fixed_words)\b"
    claim = (
        rf"{subject} (is|are|were|perform|performs|performed) (equal|equally|equivalent|the same)\b|\bno difference\b"
    )
    for sentence in re.split(r"(?<=[.!?])\s+", norm_ws(text)):
        denied = re.search(r"\b(not|never|cannot)\b[^.]*\bequal", sentence, re.IGNORECASE)
        assert denied or not re.search(claim, sentence, re.IGNORECASE), f"the report claims equality: {sentence!r}"


# -- golden sets that cannot be used (AC-004-02) ---------------------------------------------------------------------
Files = dict[str, Any]  # file name without extension → item, or the text of the file


def two_golden_files() -> Files:
    return {
        "alpha-1": reviewed(make_item("alpha-1", made_up_passage(1))),
        "alpha-2": reviewed(make_item("alpha-2", made_up_passage(2))),
    }


def _drop(key: str) -> Callable[[Files], None]:
    return lambda files: files["alpha-1"].pop(key)


def _put(**fields: Any) -> Callable[[Files], None]:
    return lambda files: files["alpha-1"].update(fields)


def _drop_in_passage(key: str) -> Callable[[Files], None]:
    return lambda files: files["alpha-1"]["passages"][0].pop(key)


def _put_in_passage(**fields: Any) -> Callable[[Files], None]:
    return lambda files: files["alpha-1"]["passages"][0].update(fields)


def _raw(text: str) -> Callable[[Files], None]:
    return lambda files: files.update({"alpha-1": text})


def _same_question(files: Files) -> None:
    files["alpha-2"]["question"] = "  " + files["alpha-1"]["question"].upper().replace(" ", "  ")


# Each case changes `two_golden_files`; the message has to match every pattern.
MALFORMED = [
    pytest.param(_drop("id"), (r"alpha-1\.toml", r"\bid\b"), id="no id"),
    pytest.param(_put(id=""), (r"alpha-1\.toml", r"\bid\b"), id="blank id"),
    pytest.param(_drop("question"), ("alpha-1", "question"), id="no question"),
    pytest.param(_put(question=" \t"), ("alpha-1", "question"), id="blank question"),
    pytest.param(
        lambda f: f["alpha-2"].update(id="alpha-1"),
        (r"alpha-1", r"alpha-2\.toml", r"repeat|duplicate|twice|already|same"),
        id="repeated id",
    ),
    pytest.param(
        _same_question,
        ("alpha-1", "alpha-2", r"question", r"repeat|duplicate|twice|already|same"),
        id="repeated question",
    ),
    *(
        pytest.param(_drop_in_passage(key), ("alpha-1", key), id=f"passage without {key}")
        for key in ("source_url", "sha256", "page", "text")
    ),
    pytest.param(_put_in_passage(text=" "), ("alpha-1", "text"), id="passage with blank text"),
    pytest.param(
        _put_in_passage(text=" ".join(filler("long", 41))), ("alpha-1", r"\b4[01]\b"), id="passage of 41 words"
    ),
    pytest.param(_drop("passages"), ("alpha-1", "passages|unsupported"), id="no passages and no mark"),
    pytest.param(_put(unsupported=True), ("alpha-1", "unsupported"), id="passages and mark"),
    pytest.param(_drop("reviewed_by"), ("alpha-1", "reviewed_by"), id="golden without reviewer"),
    pytest.param(_drop("reviewed_at"), ("alpha-1", "reviewed_at"), id="golden without review date"),
    pytest.param(_raw('id = "alpha-1\n'), (r"alpha-1\.toml",), id="invalid TOML"),
    pytest.param(_put_in_passage(page="one"), ("alpha-1", "page"), id="wrong type"),
    pytest.param(_put(referense_answer="A made-up answer."), ("alpha-1", "referense_answer"), id="unknown key"),
    pytest.param(_put_in_passage(pages=2), ("alpha-1", r"\bpages\b"), id="unknown key in a passage"),
]


def assert_names(run: CliRun, patterns: Iterable[str]) -> None:
    for pattern in patterns:
        assert re.search(pattern, run.output, re.IGNORECASE), f"nothing matches {pattern!r}\n{run.describe()}"


def assert_stopped_before_database_and_models(ev: EvalEnv, run: CliRun, connection: Connection) -> None:
    for part in (connection.port, connection.dbname, connection.password):
        assert part not in run.output, f"the database was read\n{run.describe()}"
    assert ev.models.loaded == [], "a model was loaded"


# -- model that fails on one question (AC-004-09) --------------------------------------------------------------------
@dataclass
class FailsOnQuestion(ModelDoubles):
    """Both models work, except for one question at one stage."""

    stage: str = RERANKING
    question: str = ""

    def _load_embedder(self, spec: Any) -> EmbedderDouble:
        super()._load_embedder(spec)
        return _EmbedderFailsOnQuestion(self)

    def _load_reranker(self, spec: Any) -> RerankerDouble:
        super()._load_reranker(spec)
        return _RerankerFailsOnQuestion(self)

    def fail_if(self, stage: str, question: str) -> None:
        if (stage, question) == (self.stage, self.question):
            raise model_error(stage)


class _EmbedderFailsOnQuestion(EmbedderDouble):
    doubles: FailsOnQuestion

    def embed_query(self, text: str) -> Any:
        self.doubles.fail_if(EMBEDDING, text)
        return super().embed_query(text)


class _RerankerFailsOnQuestion(RerankerDouble):
    doubles: FailsOnQuestion

    def score(self, query: str, passages: Sequence[str]) -> list[Any]:
        self.doubles.fail_if(RERANKING, query)
        return super().score(query, passages)
