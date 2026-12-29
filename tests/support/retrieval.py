"""Helpers for the hybrid retrieval acceptance tests (spec 003); fixtures live in tests/retrieval/conftest.py.

`RetrievalEnv` runs the CLI in process with the model doubles installed, and inserts small documents directly into the
migrated schema when a test needs exact control over the chunks. The doubles are installed when a command runs, not in
the fixtures, so a missing implementation fails the test and not its setup.
"""

from __future__ import annotations

import json
import re
import socket
import uuid
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from typing import Any
from urllib.parse import quote

import pytest

from tests.conftest import PgSchema, with_search_path
from tests.support.ingest import EXIT_FATAL, EXIT_OK, CliRun, IngestEnv, assert_exit, norm_ws, run_cli, sha256
from tests.support.models import ModelDoubles
from tests.support.structure import FIXED, STRUCTURE

MARKER_LABELS = ("preamble", "alert", "structure_not_recognized")  # chunker markers, not words of the report
JSON_KEYS = {"query", "strategy", "reranked", "notices", "results", "durations_ms"}
STAGES = ("query_embedding", "lexical", "semantic", "fusion", "reranking", "total")


def searchable_text(section: str | None, text: str) -> str:
    """The text that is indexed and embedded (AC-003-07): the label, unless it is a marker, and the chunk text."""
    return text if section is None or section in MARKER_LABELS else f"{section} {text}"


@dataclass(frozen=True)
class Seed:
    """One chunk to insert."""

    text: str
    section: str | None = None
    pages: tuple[int, int] = (1, 1)
    ordinal: int | None = None  # default: its position


@dataclass
class RetrievalEnv:
    models: ModelDoubles
    monkeypatch: pytest.MonkeyPatch
    pg: PgSchema | None = None
    source: IngestEnv | None = None  # the fake bsee.gov, for the tests that run `ingest` and `rechunk`

    @property
    def db(self) -> PgSchema:
        assert self.pg is not None, "this test did not request a database"
        return self.pg

    @property
    def bsee(self) -> IngestEnv:
        assert self.source is not None, "this test did not request the fake bsee.gov"
        return self.source

    def setenv(self, name: str, value: str | int) -> None:
        self.monkeypatch.setenv(name, str(value))

    # -- commands --------------------------------------------------------------------------------------------
    def run(self, *args: str) -> CliRun:
        """Run a command; afterwards `models` holds only what this command loaded and sent."""
        self.models.install(self.monkeypatch)
        self.models.clear_log()
        return run_cli(*args)

    def embed(self, *strategies: str) -> CliRun:
        return self.run("embed", *(arg for s in strategies for arg in ("--strategy", s)))

    def search(self, query: str, *args: str) -> CliRun:
        return self.run("search", query, *args)

    def search_json(self, query: str, *args: str, code: int = EXIT_OK) -> dict[str, Any]:
        """The parsed `--json` output of a search that ended with `code`; stdout holds nothing else."""
        run = self.search(query, "--json", *args)
        assert_exit(run, code)
        payload = json.loads(run.stdout)
        assert isinstance(payload, dict)
        return payload

    # -- corpus ----------------------------------------------------------------------------------------------
    def add_document(
        self, name: str, seeds: Sequence[Seed | str], *, chunker: str = FIXED, doc_type: str = "district_report"
    ) -> list[int]:
        """Insert chunks of one strategy (and their document, the first time); returns the chunk ids in order."""
        chunks = [s if isinstance(s, Seed) else Seed(s) for s in seeds]
        page_count = max((s.pages[1] for s in chunks), default=1)
        self.db.conn.execute(
            "INSERT INTO documents (source_url, doc_type, listing_url, sha256, retrieved_at, raw_path, page_count, "
            "image_only) VALUES (%s, %s, 'https://reports.example.test/list', %s, now(), %s, %s, false) "
            "ON CONFLICT (source_url) DO NOTHING",
            (doc_url(name), doc_type, sha256(name.encode()), f"raw/{name}.pdf", page_count),
        )
        document_id = self.db.scalar("SELECT id FROM documents WHERE source_url = %s", (doc_url(name),))
        ids = []
        for i, s in enumerate(chunks):
            ids.append(
                self.db.scalar(
                    "INSERT INTO chunks (document_id, chunker, chunker_params, ordinal, page_start, page_end, text, "
                    "char_count, word_count, section) VALUES (%s, %s, '{}', %s, %s, %s, %s, %s, %s, %s) RETURNING id",
                    (
                        document_id,
                        chunker,
                        i if s.ordinal is None else s.ordinal,
                        *s.pages,
                        s.text,
                        len(s.text),
                        len(s.text.split()),
                        s.section,
                    ),
                )
            )
        return ids

    # -- database --------------------------------------------------------------------------------------------
    def chunk_rows(self) -> list[tuple[Any, ...]]:
        """Everything AC-003-01 says must not change, for every chunk."""
        return self.db.rows(
            "SELECT id, document_id, chunker, ordinal, page_start, page_end, text, section FROM chunks ORDER BY id"
        )

    def chunk_ids(self, source_url: str | None = None) -> set[int]:
        rows = self.db.rows(
            "SELECT c.id FROM chunks c JOIN documents d ON d.id = c.document_id "
            "WHERE %(url)s::text IS NULL OR d.source_url = %(url)s",
            {"url": source_url},
        )
        return {r[0] for r in rows}

    def searchable_texts(self, chunk_ids: Iterable[int]) -> list[str]:
        rows = self.db.rows("SELECT section, text FROM chunks WHERE id = ANY(%s)", (list(chunk_ids),))
        return sorted(searchable_text(section, text) for section, text in rows)

    def embeddings(self) -> dict[int, list[float]]:
        """Stored vectors by chunk id; fails if a chunk has more than one."""
        rows = self.db.rows("SELECT chunk_id, embedding::text FROM chunk_embeddings")
        found = {chunk_id: json.loads(vector) for chunk_id, vector in rows}
        assert len(found) == len(rows), "a chunk has more than one embedding"
        return found


def doc_url(name: str) -> str:
    return f"https://reports.example.test/{name}.pdf"


# -- reading the output -------------------------------------------------------------------------------------------
def numbers(text: str) -> list[int]:
    """The whole numbers of a text, without the parts of names, URLs and decimals."""
    return [int(x) for x in re.findall(r"(?<![\w.\-/])\d+(?!\w|\.\d)", text.replace(",", ""))]


def strategy_block(stdout: str, strategy: str) -> str:
    """The lines of the `embed` summary about one strategy: each line that names it and those that follow, until
    another strategy is named. The plan does not fix the layout, only that the figures are given per strategy."""
    current: str | None = None
    lines = []
    for line in stdout.splitlines():
        named = [s for s in (FIXED, STRUCTURE) if s in line]
        if named:
            current = named[0]
        if current == strategy:
            lines.append(line)
    assert lines, f"the summary does not name {strategy}:\n{stdout}"
    return "\n".join(lines)


def notice_codes(payload: dict[str, Any]) -> set[str]:
    return {n["code"] for n in payload["notices"]}


def notice(payload: dict[str, Any], code: str) -> str:
    messages = [n["message"] for n in payload["notices"] if n["code"] == code]
    assert len(messages) == 1, f"expected one {code} notice: {payload['notices']}"
    return str(messages[0])


def result_ids(payload: dict[str, Any]) -> list[int]:
    return [r["chunk_id"] for r in payload["results"]]


def found_by(payload: dict[str, Any]) -> dict[int, set[str]]:
    return {r["chunk_id"]: set(r["found_by"]) for r in payload["results"]}


def assert_notice_in_text(run: CliRun, payload: dict[str, Any], code: str) -> None:
    """The text output carries the same sentence as the JSON notice."""
    assert norm_ws(notice(payload, code)) in norm_ws(run.stdout), run.describe()


def assert_fatal_without_results(run: CliRun, texts: Iterable[str] = ()) -> None:
    assert_exit(run, EXIT_FATAL)
    assert '"results"' not in run.stdout, run.describe()
    for text in texts:
        assert text not in run.output, f"a fatal search must print no results:\n{run.describe()}"


# -- database problems (AC-003-09, AC-003-12) ---------------------------------------------------------------------
def free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


@dataclass(frozen=True)
class Connection:
    host: str
    port: str
    dbname: str
    password: str
    url: str


def closed_connection() -> Connection:
    """A connection URL to a port where nothing listens."""
    port, password = str(free_port()), "Sup3r-S3cret-pw-" + uuid.uuid4().hex[:8]
    url = f"postgresql://search_user:{password}@127.0.0.1:{port}/corpus_offline"
    return Connection("127.0.0.1", port, "corpus_offline", password, url)


def limited_connection(pg: PgSchema, role: str, password: str) -> Connection:
    """The test schema through a role whose password is distinctive enough to look for in the output."""
    host, port, dbname = (
        str(pg.params.get(k, d)) for k, d in (("host", "localhost"), ("port", "5432"), ("dbname", ""))
    )
    url = with_search_path(f"postgresql://{role}:{quote(password, safe='')}@{host}:{port}/{dbname}", pg.schema)
    return Connection(host, port, dbname, password, url)


def assert_names_connection(run: CliRun, connection: Connection) -> None:
    for part in (connection.host, connection.port, connection.dbname):
        assert part in run.output, f"the error does not name {part}\n{run.describe()}"
    assert connection.password not in run.output, "the password must never be printed"


def migrate_to_0002(pg: PgSchema, role: str, monkeypatch: pytest.MonkeyPatch) -> None:
    """A schema created before this spec: 0001 and 0002 applied, 0003 pending; readable by `role`."""
    from offshore_rag.db import migrate as m

    available = m._available()
    with monkeypatch.context() as patch:
        patch.setattr(m, "_available", lambda: {k: v for k, v in available.items() if k < "0003"})
        m.migrate(pg.conn)
    pg.conn.execute(f'GRANT SELECT ON ALL TABLES IN SCHEMA "{pg.schema}" TO {role}')
