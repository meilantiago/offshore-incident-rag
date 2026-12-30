# 003 — Tasks

Small, ordered tasks grouped in milestones. Each milestone is one invocation of its agent in `/sdd-build` and one commit. A task is closed (`[x]`) only when its "Done when" is green. The red commit with the acceptance tests is always first, outside the milestones.

Integration tests need Postgres: `docker compose up -d db` and `TEST_DATABASE_URL` set (see `.env.example`). No task before T13 needs the real models or their packages.

- [x] **T01** Red acceptance tests and model doubles
  - AC: AC-003-01, AC-003-02, AC-003-03, AC-003-04, AC-003-05, AC-003-06, AC-003-07, AC-003-08, AC-003-09, AC-003-10, AC-003-11, AC-003-12
  - Files: `tests/retrieval/__init__.py`, `tests/retrieval/conftest.py`, `tests/retrieval/test_embed_build.py` (AC-003-01, AC-003-02, AC-003-03), `tests/retrieval/test_embed_errors.py` (the embedding build in AC-003-10, AC-003-11, AC-003-12), `tests/retrieval/test_search_results.py` (AC-003-04, AC-003-07, AC-003-08, the query and lexical parts of AC-003-03), `tests/retrieval/test_search_ranking.py` (AC-003-05, AC-003-06), `tests/retrieval/test_search_errors.py` (AC-003-09 and the search part of AC-003-10, AC-003-11, AC-003-12), `tests/support/models.py` (embedder and reranker doubles), `tests/support/retrieval.py` (small corpus inserted directly, CLI helpers)
  - Test first: the tests themselves, written by `test-writer` from the spec, `plan.md#Contracts` and `plan.md#Test strategy`
  - Done when: `python -m pytest tests/retrieval -q` runs every new test and each fails for lack of `offshore_rag.retrieval`, its commands or its tables, not for syntax, fixture or infrastructure errors; `python -m pytest tests/unit tests/ingestion tests/support -q` still passes; `python scripts/traceability.py` lists all 12 ACs of 003 as covered

## H1 — Storage, configuration and local models
- Agent: implementer
- Model: sonnet
- Context: `plan.md#Searchable text` `plan.md#Model loading` `plan.md#Data model` `plan.md#Package layout` `plan.md#Model interfaces` `docs/adr/0004-retrieval-models.md#Decision`

- [x] **T02** Migration 0003: searchable text, full-text index and embedding tables
  - AC: AC-003-01, AC-003-02, AC-003-07
  - Files: `src/offshore_rag/db/migrations/0003_retrieval.sql`, `tests/unit/test_migrate.py`, `tests/unit/test_cli_migrate.py`
  - Test first: `tests/unit/test_migrate.py` — 0003 applies on a clean schema and on one migrated to 0002 with stored chunks, whose `search_vector` is filled; the `vector` extension is in `public` and still exists after the test schema is dropped; `chunk_search_text` adds a real label and leaves out `preamble`, `alert` and `structure_not_recognized`; deleting a chunk deletes its embeddings
  - Done when: `python -m pytest tests/unit/test_migrate.py tests/unit/test_cli_migrate.py -q`, `python -m pytest tests/ingestion -q` and `python scripts/check.py --fast` green

- [x] **T03** Model specs, interfaces, settings and the optional `models` packages
  - AC: AC-003-06, AC-003-09, AC-003-11
  - Files: `src/offshore_rag/retrieval/__init__.py`, `src/offshore_rag/retrieval/models.py`, `src/offshore_rag/ingestion/chunking.py` (`available_strategies`), `src/offshore_rag/config.py`, `pyproject.toml`, `.env.example`, `tests/unit/test_config.py`, `tests/unit/test_chunker_plan.py`, `tests/unit/test_retrieval_models.py`
  - Test first: `tests/unit/test_config.py` — defaults and overrides of `SEARCH_RERANK` and `SEARCH_CANDIDATES`, and 0 candidates rejected; `tests/unit/test_chunker_plan.py` — `available_strategies()`; `tests/unit/test_retrieval_models.py` — both models pinned to a full commit hash, and a `ModelError` message with model, stage and reason
  - Done when: `python -m pytest tests/unit/test_config.py tests/unit/test_chunker_plan.py tests/unit/test_retrieval_models.py -q` and `python scripts/check.py --fast` green, in an environment without `sentence-transformers`

- [x] **T04** `sentence-transformers` implementations and `download_models`
  - AC: AC-003-03, AC-003-11
  - Files: `src/offshore_rag/retrieval/local_models.py`, `src/offshore_rag/retrieval/models.py` (loaders), `tests/unit/test_local_models.py`
  - Test first: `tests/unit/test_local_models.py`, with a stub `sentence_transformers` in `sys.modules` — pinned revision, local files only and offline variables set before the import; the instruction added to queries and not to passages; `truncated` above the limit and not at it; library errors, a missing package and missing files become a `ModelError`, the last two naming the command that fixes them; wrong dimension and non-finite values rejected; `download_models` asks only for the pinned commits and the needed files
  - Done when: `python -m pytest tests/unit/test_local_models.py -q` and `python scripts/check.py --fast` green

## H2 — Embedding build
- Agent: implementer
- Model: opus
- Context: `spec.md#Definitions` `plan.md#Searchable text` `plan.md#Embedding build` `plan.md#Migration 0003` `plan.md#Package layout` `plan.md#Model interfaces` `plan.md#CLI and exit codes`

- [x] **T05** `RetrievalStore`: embedding configurations, missing chunks and coverage
  - AC: AC-003-01, AC-003-02, AC-003-03, AC-003-10
  - Files: `src/offshore_rag/retrieval/store.py`, `tests/unit/test_retrieval_store.py`
  - Test first: `tests/unit/test_retrieval_store.py` (integration) — get or create a configuration; missing chunks per strategy and configuration, shortest first, with their searchable text; saving the same batch twice stores it once; coverage counts for an empty corpus, a strategy without chunks, no embeddings, another configuration only, partial and complete; truncated chunks with URL and ordinal; documents without chunks of a strategy
  - Done when: `python -m pytest tests/unit/test_retrieval_store.py -q` and `python scripts/check.py --fast` green

- [x] **T06** `run_embed` and its summary
  - AC: AC-003-01, AC-003-02, AC-003-03, AC-003-11
  - Files: `src/offshore_rag/retrieval/embed.py`, `tests/unit/test_embed_unit.py`
  - Test first: `tests/unit/test_embed_unit.py` (integration) — batches of 32, each in its own transaction; the model is not loaded when nothing is missing; a failure in the third batch keeps the first two and reports the chunks left; the summary comes from the database
  - Done when: `python -m pytest tests/unit/test_embed_unit.py -q` and `python scripts/check.py --fast` green

- [x] **T07** `offshore-rag embed`
  - AC: AC-003-01, AC-003-02, AC-003-03, AC-003-10, AC-003-11, AC-003-12
  - Files: `src/offshore_rag/cli.py`, `tests/unit/test_cli_embed.py`
  - Test first: `tests/unit/test_cli_embed.py` — default strategies and `--strategy`; an unknown strategy exits 1 before the database; exit 0 with truncated chunks listed
  - Done when: `python -m pytest tests/unit/test_cli_embed.py tests/retrieval/test_embed_build.py tests/retrieval/test_embed_errors.py -q` and `python scripts/check.py --fast` green

## H3 — Search
- Agent: implementer
- Model: opus
- Context: `spec.md#Definitions` `plan.md#Searchable text` `plan.md#Search` `plan.md#Notices` `plan.md#Output` `plan.md#Migration 0003` `plan.md#Package layout` `plan.md#Model interfaces` `plan.md#CLI and exit codes` `plan.md#JSON output` `docs/adr/0005-hybrid-search-in-postgres.md#Decision`

- [x] **T08** Lexical and semantic rankings in `RetrievalStore`
  - AC: AC-003-03, AC-003-05, AC-003-07
  - Files: `src/offshore_rag/retrieval/store.py`, `tests/unit/test_retrieval_store.py`
  - Test first: `tests/unit/test_retrieval_store.py` (integration) — a question matches chunks that share only one word; more shared words rank higher; operators, quotes and stop words in the query are harmless; the semantic order is by cosine distance within one configuration; both keep to one strategy and break ties by chunk id; a term found only in the label matches
  - Done when: `python -m pytest tests/unit/test_retrieval_store.py -q` and `python scripts/check.py --fast` green

- [x] **T09** `fuse` and `run_search`: checks, stages, reranking and timings
  - AC: AC-003-04, AC-003-05, AC-003-06, AC-003-09, AC-003-10, AC-003-11
  - Files: `src/offshore_rag/retrieval/search.py`, `tests/unit/test_search_unit.py`
  - Test first: `tests/unit/test_search_unit.py` — `fuse` with one list, both lists, ties and an empty list; the candidate count is never below the limit; reranking order, ties and off; each coverage state gives its error or its warning; every stage timed, and `reranking` null when off
  - Done when: `python -m pytest tests/unit/test_search_unit.py -q` and `python scripts/check.py --fast` green

- [x] **T10** Notices, text output and JSON output
  - AC: AC-003-03, AC-003-04, AC-003-06, AC-003-08, AC-003-10
  - Files: `src/offshore_rag/retrieval/search.py` (notices), `src/offshore_rag/retrieval/output.py`, `tests/unit/test_search_output.py`
  - Test first: `tests/unit/test_search_output.py` — each notice code under its condition, a query made only of stop words included; the text output shows every field and the exact stored text; the JSON output has the shape of the plan
  - Done when: `python -m pytest tests/unit/test_search_output.py -q` and `python scripts/check.py --fast` green

- [x] **T11** `offshore-rag search`
  - AC: AC-003-04, AC-003-05, AC-003-06, AC-003-07, AC-003-08, AC-003-09, AC-003-10, AC-003-11, AC-003-12
  - Files: `src/offshore_rag/cli.py`, `tests/unit/test_cli_search.py`
  - Test first: `tests/unit/test_cli_search.py` — order of the checks (input, database, coverage, models); `--limit 0` exits 1 and not 2; the query is absent from the logs; output redirected with a non-UTF-8 encoding does not fail; with `--json`, standard output is only the JSON document
  - Done when: `python -m pytest tests/unit/test_cli_search.py tests/retrieval -q` and `python scripts/check.py --fast` green

## H4 — Installing the real models and documentation
- Agent: implementer
- Model: sonnet
- Context: `plan.md#Model loading` `plan.md#CLI and exit codes` `plan.md#Evaluation impact` `docs/adr/0004-retrieval-models.md#Decision` `docs/adr/0004-retrieval-models.md#Consequences`

- [x] **T12** `offshore-rag models download`
  - AC: AC-003-11
  - Files: `src/offshore_rag/cli.py`, `tests/unit/test_cli_models.py`
  - Test first: `tests/unit/test_cli_models.py`, with a stubbed downloader — exit 0 names both models and commits; a download failure exits 1 and names the model; a missing package exits 1 with the install command; the database is not needed
  - Done when: `python -m pytest tests/unit/test_cli_models.py -q` and `python scripts/check.py --fast` green

- [x] **T13** Local-only test of the real models
  - AC: AC-003-03, AC-003-11
  - Files: `tests/retrieval/test_real_models.py` (marker `llm`), `pyproject.toml` (pytest leaves out `llm` tests unless they are asked for with `-m llm`)
  - Test first: `tests/retrieval/test_real_models.py` — both models load from local files; dimension 384 and normalized vectors; a text over 512 tokens is `truncated`; a relevant passage scores above an unrelated one in both models
  - Done when: `python -m pytest tests/retrieval -q` green and reporting the `llm` tests as deselected, and `python scripts/check.py --fast` green. The run with `python -m pytest tests/retrieval/test_real_models.py -m llm -q` needs the user's permission to download the packages and models; without it, it is reported as not run

- [x] **T14** README and ADR status
  - AC: AC-003-04, AC-003-11
  - Files: `README.md`, `docs/adr/0004-retrieval-models.md`, `docs/adr/0005-hybrid-search-in-postgres.md`
  - Test first: none (documentation); the commands in the README are the ones tested in T07, T11 and T12
  - Done when: the README covers installing the models, `embed` and `search`, and makes no quality claim; both ADRs say accepted, with the approval date of the spec; `python scripts/check.py --all` green

## Verification fixes
Confirmed findings from `/sdd-verify`, as loose T90+ tasks. Each may carry its own `Context`.

- [x] **T90** The reranker reads its input limit from a property that is not deprecated
  - AC: AC-003-11
  - Files: `src/offshore_rag/retrieval/local_models.py`, `tests/unit/test_local_models.py`
  - Test first: `tests/unit/test_local_models.py` — the stub library offers only `max_seq_length`, as the real one will once the old name is removed
  - Done when: `python -m pytest tests/unit/test_local_models.py -q` green and `python scripts/check.py --fast` green
  - Context: `plan.md#Search`
  - Why: the first run of the real-model test warned that `CrossEncoder.max_length` is deprecated in `sentence-transformers` 6.3 and renamed `max_seq_length`.

- [x] **T91** A damaged or incomplete model is a clean fatal error, and never a different model
  - AC: AC-003-11
  - Files: `src/offshore_rag/retrieval/local_models.py`, `tests/unit/test_local_models.py`, `tests/retrieval/test_real_models.py`
  - Test first: `tests/unit/test_local_models.py` — (a) an exception of any type (for example `TypeError`, or one of the library's own that derives from `Exception`) while loading or running either model becomes a `ModelError` with the model and the stage; (b) with each file that a pinned model needs missing from the cache in turn, loading that model is a `ModelError` that names the file and `offshore-rag models download`, even though the library loads without complaint
  - Done when: `python -m pytest tests/unit/test_local_models.py tests/retrieval -q` green and `python scripts/check.py --fast` green
  - Context: `plan.md#Search`
  - Why: `_loading` and `_running` map only four exception types, so a truncated `model.safetensors` (`SafetensorError`) or a missing `1_Pooling/config.json` (`TypeError`) ends in a traceback that names neither model nor stage. Without `modules.json` the library silently builds another pipeline: the vector of the same sentence has cosine 0.95 with the right one, and `embed` would store it under the pinned configuration, mixed with correct vectors.

- [x] **T92** Words joined by a slash or a period are found by lexical search
  - AC: AC-003-05, AC-003-08
  - Files: `src/offshore_rag/db/migrations/0003_retrieval.sql`, `src/offshore_rag/retrieval/store.py`, `tests/retrieval/test_search_joined_words.py`, `tests/unit/test_migrate.py`, `tests/unit/test_retrieval_store.py`
  - Test first: `tests/retrieval/test_search_joined_words.py` — with chunks that hold "galley/diner", "SLIP/TRIP/FALL" and "fell.The", `search` for one of the joined words finds the chunk by lexical search and gives no `no_lexical_match` notice, also when the query itself is joined ("trip/fall"); the text shown is the stored one. `tests/unit/test_migrate.py` — `split_joined_words` leaves "3.5 psi", "5/8", "10/30/2019", "H2S/15MIN" and a final period as they are
  - Done when: `python -m pytest tests/retrieval tests/unit/test_migrate.py tests/unit/test_retrieval_store.py -q` green and `python scripts/check.py --fast` green
  - Context: `plan.md#Search` `plan.md#Migration 0003`
  - Why: Postgres reads "galley/diner" as a file path and "fell.The" as a host, and indexes each as one word. `search "diner"` said that no chunk contains the word while its first two results showed it, and "supervisor" missed 552 chunks. Migration 0003 is edited in place: it has not been merged or applied to the user's corpus.

- [ ] **T93** Separating joined words keeps abbreviations whole and reaches list items
  - AC: AC-003-05, AC-003-08
  - Files: `src/offshore_rag/db/migrations/0003_retrieval.sql`, `tests/retrieval/test_search_joined_words.py`, `tests/unit/test_migrate.py`, `tests/unit/test_retrieval_store.py`
  - Test first: `tests/retrieval/test_search_joined_words.py` — `search "A/C"` finds by lexical search the chunk with "A/C" and not one with a loose "c"; "rosebud" finds "3.Rosebud" and "supervisor" finds "REPRESENTATIVE /SUPERVISOR", without the `no_lexical_match` notice. `tests/unit/test_migrate.py` — "A/C", "p.m.", "U.S.", "L.L.C." and "M/V" stay as they are, "a.m.The" becomes "a.m The" and "fell.A" becomes "fell A"
  - Done when: `python -m pytest tests/retrieval tests/unit/test_migrate.py tests/unit/test_retrieval_store.py -q` green and `python scripts/check.py --fast` green
  - Context: `plan.md#Migration 0003`
  - Why: the rule of T92 turned "A/C" into a search for the letter "c" (516 chunks instead of 2, and none of the first 50 contains it), and "rosebud" still got the false notice. The new rule was compared with the old one on the local corpus (ADR-0005). Cases of T92 that expect a single letter to be separated follow the new plan.
