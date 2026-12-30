"""The text and JSON formats of a search response (plan.md#Output, plan.md#JSON output)."""

from __future__ import annotations

import json
from dataclasses import asdict

from offshore_rag.retrieval.search import SearchResponse, SearchResult


def format_text(response: SearchResponse) -> str:
    """The notices, then one block per result that ends with its text exactly as stored."""
    notices = "\n".join(f"Note: {n.message}" for n in response.notices)
    return "\n\n".join([notices, *(_block(r) for r in response.results)])


def _block(result: SearchResult) -> str:
    pages = (
        f"page {result.page_start}"
        if result.page_start == result.page_end
        else f"pages {result.page_start}-{result.page_end}"
    )
    lines = [
        f"{result.rank}. {result.doc_type}, {pages}",
        f"   source: {result.source_url}",
        f"   chunk: {result.chunk_id} (strategy {result.strategy})",
    ]
    if result.section is not None:
        lines.append(f"   section: {result.section}")
    lines.append(f"   found by: {', '.join(result.found_by)}")
    return "\n".join(lines) + f"\n\n{result.text}"


def format_json(response: SearchResponse) -> str:
    durations = asdict(response.durations_ms)
    data = {
        "query": response.query,
        "strategy": response.strategy,
        "reranked": response.reranked,
        "notices": [asdict(n) for n in response.notices],
        "results": [asdict(r) for r in response.results],
        "durations_ms": {stage: None if ms is None else round(ms, 1) for stage, ms in durations.items()},
    }
    # ASCII only: a program that reads the output through a pipe may not expect UTF-8 (Windows PowerShell).
    return json.dumps(data, indent=2)
