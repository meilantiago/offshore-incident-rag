"""AC-004-12: `offshore-rag pin-manifest` records in the manifest the hash of each stored document."""

from __future__ import annotations

import re

import pytest

from tests.support import pdfs
from tests.support.evaluation import EvalEnv, manifest_bytes, manifest_entry
from tests.support.ingest import EXIT_FATAL, EXIT_OK, EXIT_PARTIAL, assert_exit, sha256
from tests.support.retrieval import (
    assert_names_connection,
    doc_url,
    limited_connection,
    migrate_to_0002,
)

HASH = {name: sha256(name.encode()) for name in ("a", "b", "c")}  # what `add_report` stores
OTHER_HASH = "d4" * 32


@pytest.mark.integration
def test_ac_004_12_fills_the_hash_of_every_ingested_document(pipeline_eval: EvalEnv) -> None:
    """AC-004-12: after `ingest`, every empty hash becomes the sha256 of the PDF, nothing else in the file changes, and
    a second run leaves it byte-identical."""
    bsee = pipeline_eval.bsee
    served = {name: pdfs.text_pdf(1, tag=name) for name in ("one", "two")}
    urls = {name: bsee.serve_pdf(f"/files/{name}.pdf", data) for name, data in served.items()}
    pipeline_eval.write_manifest([manifest_entry(url) for url in urls.values()])
    assert_exit(bsee.ingest(), EXIT_OK)
    before = pipeline_eval.files()

    run = pipeline_eval.run("pin-manifest")

    assert_exit(run, EXIT_OK)
    pinned = manifest_bytes([manifest_entry(urls[name], sha=sha256(served[name])) for name in served])
    assert pipeline_eval.files() == {**before, "corpus/manifest.jsonl": pinned}
    assert_exit(pipeline_eval.run("pin-manifest"), EXIT_OK)
    assert pipeline_eval.manifest_path.read_bytes() == pinned
    assert pipeline_eval.models.loaded == []


@pytest.mark.integration
def test_ac_004_12_lists_what_it_does_not_pin(ev: EvalEnv) -> None:
    """AC-004-12: an entry that is not stored and one with another hash are listed and left as they are, exit 3; the
    others are filled."""
    for name in ("a", "b", "c"):
        ev.add_report(name, ["A made-up page."])
    ev.write_manifest(
        [
            manifest_entry(doc_url("a")),
            manifest_entry(doc_url("b"), sha=OTHER_HASH),
            manifest_entry(doc_url("c"), sha=HASH["c"]),
            manifest_entry(doc_url("not-stored")),
        ]
    )

    run = ev.run("pin-manifest")

    assert_exit(run, EXIT_PARTIAL)
    assert ev.manifest_path.read_bytes() == manifest_bytes(
        [
            manifest_entry(doc_url("a"), sha=HASH["a"]),
            manifest_entry(doc_url("b"), sha=OTHER_HASH),
            manifest_entry(doc_url("c"), sha=HASH["c"]),
            manifest_entry(doc_url("not-stored")),
        ]
    )
    assert doc_url("b") in run.output and doc_url("not-stored") in run.output, run.describe()
    assert doc_url("a") not in run.output and doc_url("c") not in run.output, "only what needs attention is listed"


@pytest.mark.integration
@pytest.mark.parametrize(
    ("content", "named"),
    [
        pytest.param(None, r"manifest", id="missing"),
        pytest.param(b"{not json\n", r"line\W*1\b", id="malformed"),
        pytest.param(manifest_bytes([manifest_entry("not-a-url")]), "not-a-url", id="entry that is not valid"),
        pytest.param(b"", r"empty", id="empty"),
    ],
)
def test_ac_004_12_unusable_manifest_is_fatal(ev: EvalEnv, content: bytes | None, named: str) -> None:
    """AC-004-12: with a missing or malformed manifest, fatal; the file is not created nor changed."""
    ev.add_report("a", ["A made-up page."])
    if content is not None:
        ev.manifest_path.parent.mkdir(parents=True)
        ev.manifest_path.write_bytes(content)
    before = ev.files()

    run = ev.run("pin-manifest")

    assert_exit(run, EXIT_FATAL)
    assert re.search(named, run.output, re.IGNORECASE), run.describe()
    assert ev.files() == before


def test_ac_004_12_unreachable_database_leaves_the_manifest_as_it_is(offline_eval: EvalEnv) -> None:
    """AC-004-12: Postgres unreachable → fatal, connection named without the password, file untouched."""
    offline_eval.write_manifest([manifest_entry(doc_url("a"))])
    before = offline_eval.files()
    connection = offline_eval.unreachable_database()

    run = offline_eval.run("pin-manifest")

    assert_exit(run, EXIT_FATAL)
    assert_names_connection(run, connection)
    assert offline_eval.files() == before


@pytest.mark.integration
@pytest.mark.parametrize("schema", ["missing", "before_0003"])
def test_ac_004_12_unmigrated_database_leaves_the_manifest_as_it_is(
    unmigrated_eval: EvalEnv, limited_role: tuple[str, str], schema: str
) -> None:
    """AC-004-12: schema missing or not fully migrated → fatal, file untouched."""
    role, password = limited_role
    if schema == "before_0003":
        migrate_to_0002(unmigrated_eval.db, role, unmigrated_eval.monkeypatch)
    connection = limited_connection(unmigrated_eval.db, role, password)
    unmigrated_eval.setenv("DATABASE_URL", connection.url)
    unmigrated_eval.write_manifest([manifest_entry(doc_url("a"))])
    before = unmigrated_eval.files()

    run = unmigrated_eval.run("pin-manifest")

    assert_exit(run, EXIT_FATAL)
    assert_names_connection(run, connection)
    assert re.search(r"schema|migrat", run.output, re.IGNORECASE), run.describe()
    assert unmigrated_eval.files() == before
