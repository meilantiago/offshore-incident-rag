# offshore-incident-rag

Grounded question answering over public offshore safety reports from the US Bureau of Safety and Environmental Enforcement (BSEE): incident investigations and Safety Alerts.

Ask *"What root causes did BSEE panels find in crane boom failures?"* and get an answer that cites the document and page of every claim, or an explicit statement that the corpus does not support an answer.

> **Status:** under construction. The engineering process and harness are in place; the pipeline is being built spec by spec. See [docs/specs/STATUS.md](docs/specs/STATUS.md) for what is done, with the gates that prove it.

## What it will do

| Stage | Approach |
|---|---|
| Ingestion | Manifest-driven download with provenance (source URL, date, content hash), PDF parsing with page numbers and tables, incremental re-ingestion |
| Retrieval | Hybrid search in Postgres (pgvector + full-text), reciprocal rank fusion, cross-encoder reranking |
| Answering | LangGraph flow: retrieve → grade evidence → rewrite query → generate → verify citations → refuse when unsupported |
| Models | Local open models (Ollama, sentence-transformers) by default, hosted providers behind the same interface |
| Evaluation | Frozen human-curated golden set; recall@k, MRR, faithfulness, correct-refusal rate; bootstrap confidence intervals and paired tests between configurations; regression gate in CI |
| Service | FastAPI with streaming, Docker Compose, structured logs with per-stage latency and token counts |

The roadmap is in [docs/product/roadmap.md](docs/product/roadmap.md) and the stack decision in [ADR-0001](docs/adr/0001-stack.md).

## How it is built

The repository is developed with spec-driven development and a Claude Code harness:

1. Every change starts as a spec with numbered acceptance criteria (`AC-NNN-XX`), a technical plan and small tasks.
2. A person approves spec + plan; the approval stores a hash, so any later change to the contract invalidates it.
3. Acceptance tests are written first, from the spec, and committed red. Implementation happens milestone by milestone.
4. "Done" is decided by deterministic gates (`python scripts/check.py --all`): spec structure, approval hashes, AC → test traceability, secrets scan, ruff, mypy strict, pytest, and the evaluation regression gate.
5. Reviewer agents return findings, never approvals; a person merges.

Hooks enforce the rules the process depends on: agents cannot approve specs, edit the golden evaluation set, push to `main` or finish a turn with red gates. Details in [docs/workflow.md](docs/workflow.md) and [docs/constitution.md](docs/constitution.md).

## Development

```bash
python -m venv .venv
source .venv/bin/activate        # Windows: .venv\Scripts\activate
pip install -e ".[dev]"
python scripts/check.py --all
```

Integration tests need Postgres with pgvector. Start it with `docker compose up -d db` and point the tests at it:

```bash
export TEST_DATABASE_URL=postgresql://rag:rag@localhost:5432/rag   # PowerShell: $env:TEST_DATABASE_URL = "..."
offshore-rag db migrate                                            # needs DATABASE_URL (see .env.example)
```

Each test gets its own schema, so they never touch your data. CI runs the same image as a service container.

The tests that load the real models are left out by default and never run in CI. With the models installed (below), run them with `python -m pytest tests/retrieval/test_real_models.py -m llm`.

## Search

`search` finds the passages of the stored chunks closest to a query, by words (full-text search) and by meaning (embeddings). It returns the passages with their source URL and pages; it does not answer the query. Queries are in English. It needs a database that is migrated and holds chunks (`offshore-rag db migrate`, then `offshore-rag build-manifest` and `offshore-rag ingest`). `ingest` cuts documents with the `fixed_words` strategy; for `structure_aware`, add it to `CHUNKERS` and run `offshore-rag rechunk`.

### Installing the models

Both models run on your machine, on the GPU when PyTorch sees one and otherwise on the CPU. They are not part of the development install:

```bash
pip install -e ".[dev,models]"
offshore-rag models download     # about 225 MB of model weights
```

`models download` is the only command that fetches them; `embed` and `search` only read the local files, so no chunk or query is sent to a model service. It exits 0 when both models are on the machine and 1 when a download fails. Which models, at which commits, is in [ADR-0004](docs/adr/0004-retrieval-models.md).

### Building the embeddings

```bash
offshore-rag embed                             # every strategy in the database
offshore-rag embed --strategy fixed_words      # one strategy; the option can be repeated
```

Only the missing embeddings are built, so run it again after `ingest` or `rechunk`. A chunk longer than the model's input limit is embedded from the part that fits, and the summary lists it; full-text search still covers the whole chunk.

Exit codes: 0 complete (also with chunks over the limit), 1 fatal (unknown strategy, no chunks, a model failure, or a database that is unreachable or not migrated).

### Searching

```bash
offshore-rag search "What caused the crane boom to fail?"
offshore-rag search "dropped object" --strategy structure_aware --limit 5
offshore-rag search "dropped object" --json
```

The defaults are `--strategy fixed_words` and `--limit 10`. Put `--` before a query that starts with `-`. `--json` prints one JSON document with the same results and the duration of each stage.

Exit codes: 0 done, 3 results from a strategy whose embeddings are incomplete (run `embed`), 1 fatal (invalid input, no chunks or no embeddings for the strategy, a model failure, or a database that is unreachable or not migrated).

Two settings, in the environment or in `.env`:

| Setting | Default | Effect |
|---|---|---|
| `SEARCH_RERANK` | `true` | Reorder the fused candidates with the cross-encoder. `false` leaves the order of the fusion. |
| `SEARCH_CANDIDATES` | `50` | How many candidates each of the two searches contributes before the fusion (at least 1). |

How good the results are is measured in the next section.

## Evaluation of the search

`eval retrieval` measures `search` on the golden set: questions with the passages of the reports that answer them, reviewed by a person. It compares the `fixed_words` and `structure_aware` strategies on the same questions. The method is in [ADR-0006](docs/adr/0006-retrieval-evaluation-method.md).

```bash
offshore-rag pin-manifest             # record in the corpus manifest the content hash of each stored document
offshore-rag eval check               # are the golden items well formed, and are their passages in the stored corpus?
offshore-rag eval check eval/candidates
offshore-rag eval retrieval           # measure, print a summary and write a report
```

Run them from the root of the repository. They use these files:

| Path | Content |
|---|---|
| `eval/golden/` | The golden set, one TOML file per question. A person reviews every item. |
| `eval/candidates/` | Proposed questions, waiting for that review. The evaluation never uses them. |
| `eval/thresholds.toml` | The significance level of the comparison, and the quality threshold, set by a person. |
| `eval/reports/` | The reports that support the figures of this README. |
| `corpus/manifest.jsonl` | The documents that the corpus should have. The report lists the ones that are not stored. |

`eval retrieval` needs the models, and embeddings for every chunk of both strategies. It uses `SEARCH_RERANK` and `SEARCH_CANDIDATES` as `search` does. Each run writes a new `data/reports/retrieval-eval-<UTC timestamp>.json` with:

- recall@5, recall@10, MRR@10 and recall at equal text (the first 2,500 words of results), each with its 95% bootstrap interval;
- the difference between the strategies, with an exact paired test;
- the search stage and the cause of each passage that was not found;
- what was measured: golden set, corpus, models, settings and commit.

| Command | 0 | 3 | 1 |
|---|---|---|---|
| `pin-manifest` | every entry has the hash of its stored document | some entries are not stored or have another hash | fatal, and the manifest is not changed |
| `eval check` | every item matches the corpus | some items do not match, each listed with its cause | fatal |
| `eval retrieval` | complete report | report without the items that no longer match | fatal, and no report is written |

A quality threshold that is not reached does not change the exit code.

### Measured results

Measured on 2026-12-30: 50 reviewed questions (20 on district reports, 15 on panel reports, 15 on Safety Alerts) over 1,225 stored documents, with the default settings. Means over the questions, with their 95% interval:

| Metric | `fixed_words` (default) | `structure_aware` |
|---|---|---|
| recall@5 | 0.749 [0.640, 0.849] | 0.688 [0.575, 0.791] |
| recall@10 | 0.832 [0.739, 0.915] | 0.734 [0.625, 0.835] |
| MRR@10 | 0.698 [0.593, 0.799] | 0.634 [0.522, 0.745] |
| recall at equal text (2,500 words) | 0.832 [0.739, 0.915] | 0.786 [0.689, 0.873] |

- recall@k is the share of the listed passages of a question that are in the first k results. Several passages can give the same fact, so it is not the share of questions answered.
- The evaluation did not show a difference between the strategies in recall at equal text, the metric that decides the comparison: -0.046 [-0.140, +0.046], p = 0.357. That does not mean that they are equal: with 50 questions only a large difference can be shown. In recall@10 a difference was not shown either: -0.098 [-0.202, -0.001], p = 0.066. The interval leaves zero out, but the test is what decides.
- The quality threshold is a recall@10 of 0.736 for `fixed_words`. It is the lower bound of the [first measurement](eval/reports/retrieval-eval-20261230T175358.452285Z.json), 0.737, rounded down, so reaching it now proves nothing: it is there to compare later runs.
- One question was replaced after the first measurement and its passages were corrected once more, because the lists were not complete. The means and their intervals changed by less than 0.01, and no conclusion changed.
- The questions were drafted by an agent from a random sample of the documents and accepted by a person. They ask for facts that a few passages answer. Questions that ask for every incident of a kind are not measured.
- 22 documents of the manifest could not be downloaded, so they are not in the measured corpus. Safety Alert 363 is not in the manifest either, because its link in the BSEE listing is broken.

The figures are from [`eval/reports/retrieval-eval-20261230T190415.371626Z.json`](eval/reports/retrieval-eval-20261230T190415.371626Z.json).

## Data

BSEE reports are works of the US federal government. The raw corpus is downloaded by the pipeline and never committed; the repository holds the manifest that rebuilds it.

## License

MIT
