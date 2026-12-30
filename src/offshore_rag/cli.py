"""Command line: `offshore-rag db migrate | build-manifest | ingest | pin-manifest | rechunk | chunk-report | embed | search |
eval check | eval retrieval | models download`.

Exit codes: 0 ok, 3 finished but something is missing (failed documents, chunks without an embedding, manifest entries
that could not be pinned, golden items that do not match the corpus), 1 fatal.
"""

from __future__ import annotations

import sys
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import Annotated, Any

import psycopg
import typer

from offshore_rag.config import Settings, get_settings
from offshore_rag.db.connection import DatabaseUnavailable, connect
from offshore_rag.db.migrate import migrate, pending_migrations
from offshore_rag.evaluation.golden import GoldenSetError, load_items
from offshore_rag.evaluation.report import (
    EvaluationReport,
    code_version,
    format_evaluation_summary,
    write_evaluation_report,
)
from offshore_rag.evaluation.run import (
    EvaluationError,
    SearchSettings,
    load_inputs,
    run_check,
    run_retrieval_evaluation,
)
from offshore_rag.evaluation.store import EvaluationStore
from offshore_rag.ingestion.build import ManifestBuildError, build_manifest
from offshore_rag.ingestion.chunking import ChunkerConfigError, ChunkerPlan, available_strategies
from offshore_rag.ingestion.http import FetchError, PoliteClient
from offshore_rag.ingestion.manifest import ManifestError, load_manifest, pin_hashes, write_manifest
from offshore_rag.ingestion.pipeline import run_ingest
from offshore_rag.ingestion.rechunk import run_rechunk
from offshore_rag.ingestion.report import format_summary, write_report
from offshore_rag.ingestion.store import CorpusStore
from offshore_rag.ingestion.structural_report import (
    NoChunksError,
    build_structural_report,
    format_structural_summary,
    write_structural_report,
)
from offshore_rag.logging import configure_logging
from offshore_rag.retrieval import models
from offshore_rag.retrieval.embed import EmbedError, run_embed
from offshore_rag.retrieval.local_models import download_models
from offshore_rag.retrieval.models import ModelError
from offshore_rag.retrieval.output import format_json, format_text
from offshore_rag.retrieval.search import CoverageError, InvalidSearchError, SearchRequest, run_search
from offshore_rag.retrieval.store import RetrievalStore

EXIT_OK = 0
EXIT_FATAL = 1
EXIT_PARTIAL = 3

# Relative to the working directory, like `data/`.
GOLDEN_DIR = Path("eval/golden")
CANDIDATES_DIR = Path("eval/candidates")
THRESHOLDS_PATH = Path("eval/thresholds.toml")

app = typer.Typer(no_args_is_help=True, add_completion=False, help="Offshore incident corpus tools.")
db_app = typer.Typer(no_args_is_help=True, help="Database commands.")
app.add_typer(db_app, name="db")
models_app = typer.Typer(no_args_is_help=True, help="Commands for the local models.")
app.add_typer(models_app, name="models")
eval_app = typer.Typer(no_args_is_help=True, help="Evaluation on the golden set.")
app.add_typer(eval_app, name="eval")


def fatal(message: str) -> typer.Exit:
    typer.echo(f"error: {message}", err=True)
    return typer.Exit(EXIT_FATAL)


def _write_stdout_as_utf8() -> None:
    """A redirected output on Windows has an encoding that rejects characters of the reports and of item ids."""
    # The type is not checked, because there the console log format replaces the stream with a colorama wrapper, which
    # forwards the method.
    if (reconfigure := getattr(sys.stdout, "reconfigure", None)) is not None:
        reconfigure(encoding="utf-8")


@db_app.command("migrate")
def db_migrate() -> None:
    """Apply pending database migrations."""
    settings = get_settings()
    configure_logging(settings.log_format)
    try:
        with connect(settings) as conn:
            try:
                applied = migrate(conn)
            except psycopg.Error as e:
                raise fatal(
                    f"migration failed on the database ({settings.describe_database()}): {' '.join(str(e).split())}"
                ) from e
    except DatabaseUnavailable as e:
        raise fatal(str(e)) from e
    if applied:
        typer.echo("Applied migrations: " + ", ".join(applied))
    else:
        typer.echo("Database is up to date.")


@models_app.command("download")
def models_download_command() -> None:
    """Download the pinned embedding and reranking models. The only command that fetches model files."""
    settings = get_settings()
    configure_logging(settings.log_format)
    try:
        download_models()
    except ModelError as e:
        raise fatal(str(e)) from e
    typer.echo("Downloaded the models:")
    for spec in (models.EMBEDDING_MODEL, models.RERANK_MODEL):
        typer.echo(f"  - {spec.model} at commit {spec.revision}")


@app.command("build-manifest")
def build_manifest_command() -> None:
    """Walk the BSEE listing pages and write the manifest file."""
    settings = get_settings()
    configure_logging(settings.log_format)
    skipped: list[str] = []
    missing: list[FetchError] = []
    with _client(settings) as client:
        try:
            entries = build_manifest(client, settings.bsee_base_url, settings.data_dir / "listings", skipped, missing)
        except (ManifestBuildError, FetchError) as e:
            raise fatal(str(e)) from e
    write_manifest(entries, settings.manifest_path)
    if skipped:
        typer.echo(f"Skipped {len(skipped)} detail page(s) without a PDF link:")
        for url in skipped:
            typer.echo(f"  - {url}")
    if missing:
        typer.echo(f"Skipped {len(missing)} detail page(s) that do not exist:")
        for error in missing:
            typer.echo(f"  - {error.url} ({error.reason})")
    typer.echo(f"Wrote {len(entries)} entries to {settings.manifest_path}")


def _client(settings: Settings) -> PoliteClient:
    return PoliteClient(
        user_agent=settings.http_user_agent,
        rate_per_second=settings.http_rate_per_second,
        max_retries=settings.http_max_retries,
        timeout=settings.http_timeout_seconds,
    )


@contextmanager
def _migrated_database(settings: Settings) -> Iterator[psycopg.Connection[Any]]:
    """Open the database for a command that never migrates: fatal if unreachable or not fully migrated."""
    try:
        conn = connect(settings)
    except DatabaseUnavailable as e:
        raise fatal(str(e)) from e
    target = settings.describe_database()
    with conn:
        try:
            pending = pending_migrations(conn)
        except psycopg.Error as e:
            raise fatal(f"cannot read the schema of the database ({target}): {' '.join(str(e).split())}") from e
        if pending:
            raise fatal(
                f"the database schema is missing or not migrated ({target}): pending migrations "
                f"{', '.join(pending)}. Run `offshore-rag db migrate` first."
            )
        yield conn


@app.command("ingest")
def ingest_command() -> None:
    """Download, parse, chunk and store every manifest entry, then write the ingestion report."""
    settings = get_settings()
    configure_logging(settings.log_format)
    # 1. The whole manifest and the configuration are validated before any network or database access.
    try:
        entries = load_manifest(settings.manifest_path)
    except ManifestError as e:
        details = "\n".join(f"  - {p}" for p in e.problems)
        raise fatal(f"invalid manifest {settings.manifest_path}; nothing was downloaded or stored:\n{details}") from e
    try:
        plan = ChunkerPlan.from_settings(settings)
    except ChunkerConfigError as e:
        raise fatal(str(e)) from e
    # 2. The database must be reachable and fully migrated. `ingest` never migrates by itself.
    with _migrated_database(settings) as conn:
        target = settings.describe_database()
        # 3. Documents, one at a time. Per-document failures are in the report; anything else is fatal.
        with _client(settings) as client:
            try:
                report = run_ingest(entries, client, CorpusStore(conn), plan, settings.data_dir)
            except psycopg.Error as e:
                raise fatal(f"database error during ingest ({target}): {' '.join(str(e).split())}") from e
            except OSError as e:
                raise fatal(f"file system error during ingest: {e}") from e
    path = write_report(report, settings.data_dir)
    typer.echo(format_summary(report))
    typer.echo(f"Report: {path}")
    raise typer.Exit(EXIT_PARTIAL if report.has_failures else EXIT_OK)


@app.command("pin-manifest")
def pin_manifest_command() -> None:
    """Record in the manifest the content hash of each stored document."""
    settings = get_settings()
    configure_logging(settings.log_format)
    path = settings.manifest_path
    try:
        entries = load_manifest(path)
    except ManifestError as e:
        details = "\n".join(f"  - {p}" for p in e.problems)
        raise fatal(f"invalid manifest {path}; it was not changed:\n{details}") from e
    with _migrated_database(settings) as conn:
        try:
            stored = CorpusStore(conn).document_hashes()
        except psycopg.Error as e:
            raise fatal(
                f"database error during pin-manifest ({settings.describe_database()}): {' '.join(str(e).split())}"
            ) from e
    result = pin_hashes(entries, stored)
    if result.filled:  # otherwise the file keeps its bytes
        try:
            write_manifest(result.entries, path)
        except OSError as e:
            raise fatal(f"cannot write the manifest {path}: {e}") from e
    typer.echo(f"Filled {result.filled} hash(es) in {path}")
    for title, urls in (
        ("not stored", result.not_stored),
        ("stored with a hash other than the one in the manifest", result.other_hash),
    ):
        if urls:
            typer.echo(f"Left as they are, {title} ({len(urls)}):")
            for url in urls:
                typer.echo(f"  - {url}")
    raise typer.Exit(EXIT_PARTIAL if result.not_stored or result.other_hash else EXIT_OK)


@app.command("rechunk")
def rechunk_command() -> None:
    """Build the configured chunk sets for every stored document from its stored pages, without downloading."""
    settings = get_settings()
    configure_logging(settings.log_format)
    try:
        plan = ChunkerPlan.from_settings(settings)
    except ChunkerConfigError as e:
        raise fatal(str(e)) from e
    with _migrated_database(settings) as conn:
        try:
            summary = run_rechunk(CorpusStore(conn), plan)
        except psycopg.Error as e:
            raise fatal(
                f"database error during rechunk ({settings.describe_database()}): {' '.join(str(e).split())}"
            ) from e
    typer.echo(summary.format())
    raise typer.Exit(EXIT_PARTIAL if summary.has_failures else EXIT_OK)


@app.command("chunk-report")
def chunk_report_command(
    strategy: Annotated[
        list[str] | None,
        typer.Option("--strategy", help="Strategy to report (repeatable). Default: every strategy in the database."),
    ] = None,
) -> None:
    """Write the structural report of the stored chunk sets under DATA_DIR/reports/ and print its summary."""
    settings = get_settings()
    configure_logging(settings.log_format)
    with _migrated_database(settings) as conn:
        try:
            report = build_structural_report(CorpusStore(conn), strategy or None)
        except NoChunksError as e:
            raise fatal(f"{e}; no report was written") from e
        except psycopg.Error as e:
            raise fatal(
                f"database error during chunk-report ({settings.describe_database()}): {' '.join(str(e).split())}"
            ) from e
    path = write_structural_report(report, settings.data_dir)
    typer.echo(format_structural_summary(report))
    typer.echo(f"Report: {path}")
    raise typer.Exit(EXIT_PARTIAL if report.stale_chunk_sets else EXIT_OK)


@app.command("embed")
def embed_command(
    strategy: Annotated[
        list[str] | None,
        typer.Option("--strategy", help="Strategy to embed (repeatable). Default: every strategy in the database."),
    ] = None,
) -> None:
    """Build the missing embeddings of the stored chunks with the local model and print a summary."""
    settings = get_settings()
    configure_logging(settings.log_format)
    unknown = [s for s in strategy or [] if s not in available_strategies()]
    if unknown:
        raise fatal(
            f"unknown strategy {', '.join(unknown)} (available strategies: {', '.join(available_strategies())})"
        )
    with _migrated_database(settings) as conn:
        try:
            summary = run_embed(RetrievalStore(conn), strategy or None, models.load_embedder)
        except (NoChunksError, EmbedError) as e:
            raise fatal(str(e)) from e
        except psycopg.Error as e:
            raise fatal(
                f"database error during embed ({settings.describe_database()}): {' '.join(str(e).split())}"
            ) from e
    typer.echo(summary.format())


@app.command("search")
def search_command(
    query: Annotated[
        str, typer.Argument(help="What to look for, in English. Put `--` before a query that starts with -.")
    ],
    strategy: Annotated[str, typer.Option("--strategy", help="Chunking strategy to search.")] = "fixed_words",
    limit: Annotated[int, typer.Option("--limit", help="Maximum number of results, at least 1.")] = 10,
    as_json: Annotated[bool, typer.Option("--json", help="Print one JSON document instead of text.")] = False,
) -> None:
    """Find the stored passages closest to a query, by words and by meaning. It does not answer the query."""
    settings = get_settings()
    configure_logging(settings.log_format)
    try:
        request = SearchRequest(
            query=query,
            strategy=strategy,
            limit=limit,
            rerank=settings.search_rerank,
            candidates=settings.search_candidates,
        )
    except InvalidSearchError as e:
        raise fatal(str(e)) from e
    with _migrated_database(settings) as conn:
        try:
            response = run_search(RetrievalStore(conn), request, models.load_embedder, models.load_reranker)
        except (CoverageError, ModelError) as e:
            raise fatal(str(e)) from e
        except psycopg.Error as e:
            raise fatal(
                f"database error during search ({settings.describe_database()}): {' '.join(str(e).split())}"
            ) from e
    _write_stdout_as_utf8()
    typer.echo(format_json(response) if as_json else format_text(response))
    raise typer.Exit(EXIT_PARTIAL if response.partial else EXIT_OK)


@eval_app.command("check")
def eval_check_command(
    path: Annotated[Path, typer.Argument(help="An item file, or a directory of them.")] = GOLDEN_DIR,
) -> None:
    """Check that golden items, or candidates, are well formed and that the stored corpus has their passages."""
    settings = get_settings()
    configure_logging(settings.log_format)
    # Only golden items have to say who reviewed them. The files are validated before any database access.
    reviewed = path.resolve().is_relative_to(GOLDEN_DIR.resolve())
    try:
        golden = load_items(path, reviewed=reviewed)
    except GoldenSetError as e:
        details = "\n".join(f"  - {p}" for p in e.problems)
        raise fatal(f"invalid golden items in {path}; the corpus was not read:\n{details}") from e
    with _migrated_database(settings) as conn:
        try:
            summary = run_check(EvaluationStore(conn), golden)
        except EvaluationError as e:
            raise fatal(str(e)) from e
        except psycopg.Error as e:
            raise fatal(
                f"database error during eval check ({settings.describe_database()}): {' '.join(str(e).split())}"
            ) from e
    _write_stdout_as_utf8()
    typer.echo(summary.format())
    raise typer.Exit(EXIT_PARTIAL if summary.mismatches else EXIT_OK)


@eval_app.command("retrieval")
def eval_retrieval_command() -> None:
    """Measure the results of `search` on the golden set, compare the strategies and write a report."""
    settings = get_settings()
    configure_logging(settings.log_format)
    # 1. The files of the evaluation are validated before any database access.
    try:
        inputs = load_inputs(
            golden=GOLDEN_DIR, candidates=CANDIDATES_DIR, thresholds=THRESHOLDS_PATH, manifest=settings.manifest_path
        )
    except EvaluationError as e:
        raise fatal(str(e)) from e
    code = code_version()  # before the run, which is long enough for a commit in the middle of it
    # 2. The report is written only after everything has been measured.
    with _migrated_database(settings) as conn:
        try:
            evaluation = run_retrieval_evaluation(
                EvaluationStore(conn),
                RetrievalStore(conn),
                inputs,
                SearchSettings(rerank=settings.search_rerank, candidates=settings.search_candidates),
                models.load_embedder,
                models.load_reranker,
            )
        except (EvaluationError, CoverageError, ModelError) as e:
            raise fatal(str(e)) from e
        except psycopg.Error as e:
            raise fatal(
                f"database error during eval retrieval ({settings.describe_database()}): {' '.join(str(e).split())}"
            ) from e
    report = EvaluationReport(evaluation, code, generated_at=datetime.now(UTC))
    try:
        path = write_evaluation_report(report, settings.data_dir)
    except OSError as e:
        raise fatal(f"cannot write the report under {settings.data_dir}: {e}") from e
    _write_stdout_as_utf8()
    typer.echo(format_evaluation_summary(report))
    typer.echo(f"Report: {path}")
    raise typer.Exit(EXIT_OK if report.complete else EXIT_PARTIAL)
