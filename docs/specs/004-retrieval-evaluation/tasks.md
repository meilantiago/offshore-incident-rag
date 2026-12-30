# 004 — Tasks

Small, ordered tasks grouped in milestones. Each milestone is one invocation of its agent in `/sdd-build` and one commit. A task is closed (`[x]`) only when its "Done when" is green. The red commit with the acceptance tests is always first, outside the milestones.

Integration tests need Postgres: `docker compose up -d db` and `TEST_DATABASE_URL` set (see `.env.example`). No task before T13 needs the real models or the real corpus. T13 to T16 are loose tasks outside the milestones, because each one waits for the user.

- [x] **T01** Red acceptance tests and evaluation test support
  - AC: AC-004-01, AC-004-02, AC-004-03, AC-004-04, AC-004-05, AC-004-06, AC-004-07, AC-004-08, AC-004-09, AC-004-10, AC-004-11, AC-004-12
  - Files: `tests/evaluation/__init__.py`, `tests/evaluation/conftest.py`, `tests/evaluation/test_pin_manifest.py` (AC-004-12), `tests/evaluation/test_eval_check.py` (AC-004-01 and the check in AC-004-02, AC-004-03), `tests/evaluation/test_repository_files.py` (the committed golden set and thresholds, AC-004-02), `tests/evaluation/test_eval_metrics.py` (AC-004-04, AC-004-05), `tests/evaluation/test_eval_comparison.py` (AC-004-06), `tests/evaluation/test_eval_losses.py` (AC-004-07, AC-004-08), `tests/evaluation/test_eval_errors.py` (AC-004-09 and the evaluation in AC-004-02, AC-004-03), `tests/evaluation/test_eval_report.py` (AC-004-10, AC-004-11), `tests/support/evaluation.py` (item files, thresholds, manifest, documents with pages and chosen cuts)
  - Test first: the tests themselves, written by `test-writer` from the spec, `plan.md#Contracts` and `plan.md#Test strategy`. Every question is invented and about the fixtures
  - Done when: `python -m pytest tests/evaluation -q` runs every new test and each fails for lack of `offshore_rag.evaluation`, its commands or its files, not for syntax, fixture or infrastructure errors; `python -m pytest tests/unit tests/ingestion tests/retrieval tests/support -q` still passes; `python scripts/traceability.py` lists all 12 ACs of 004 as covered

## H1 — Input files and pinned manifest
- Agent: implementer
- Model: sonnet
- Context: `spec.md#Definitions` `plan.md#Golden files` `plan.md#Thresholds file` `plan.md#Pinned manifest` `plan.md#Package layout` `plan.md#CLI and exit codes`

- [x] **T02** Golden items and thresholds: loading and validation
  - AC: AC-004-02, AC-004-08, AC-004-09, AC-004-10, AC-004-11
  - Files: `src/offshore_rag/evaluation/__init__.py`, `src/offshore_rag/evaluation/golden.py`, `src/offshore_rag/evaluation/thresholds.py`, `eval/thresholds.toml` (the significance level only), `tests/unit/test_golden_unit.py`, `tests/unit/test_thresholds.py`
  - Test first: `tests/unit/test_golden_unit.py` — each malformed case of AC-004-02, plus invalid TOML, a wrong type and an unknown key, and all the problems of a set reported together with file and item id; review fields required only for golden items; a passage of 40 words accepted and one of 41 rejected; the content hash ignores comments and line endings and changes with a question. `tests/unit/test_thresholds.py` — level missing or out of range, threshold out of range, unknown key, no threshold set
  - Done when: `python -m pytest tests/unit/test_golden_unit.py tests/unit/test_thresholds.py tests/evaluation/test_repository_files.py -q` and `python scripts/check.py --fast` green

- [x] **T03** `offshore-rag pin-manifest`
  - AC: AC-004-12
  - Files: `src/offshore_rag/ingestion/manifest.py` (`pin_hashes`), `src/offshore_rag/ingestion/store.py` (hashes by URL), `src/offshore_rag/cli.py`, `tests/unit/test_manifest.py`
  - Test first: `tests/unit/test_manifest.py` — empty hashes filled and every other field equal; an entry that is not stored and one with another hash are returned as such and not changed
  - Done when: `python -m pytest tests/unit/test_manifest.py tests/evaluation/test_pin_manifest.py -q` and `python scripts/check.py --fast` green

## H2 — Passage matching and `eval check`
- Agent: implementer
- Model: opus
- Context: `spec.md#Definitions` `plan.md#Golden files` `plan.md#Passage matching` `plan.md#Data model` `plan.md#Package layout` `plan.md#CLI and exit codes` `docs/adr/0006-retrieval-evaluation-method.md#Decision`

- [x] **T04** `word_stream.py`: locating chunks in the words of their pages
  - AC: AC-004-05, AC-004-09
  - Files: `src/offshore_rag/ingestion/word_stream.py`, `src/offshore_rag/ingestion/structural_report.py` (imports it), `tests/unit/test_word_stream.py`
  - Test first: `tests/unit/test_word_stream.py` — positions as (page, index of the word on the page), counting removed words; kept words for a recognized structure and all words otherwise; two chunks with the same text get different positions; a chunk that is not in the pages is an error that names it
  - Done when: `python -m pytest tests/unit/test_word_stream.py tests/unit/test_structural_report_unit.py tests/ingestion/test_structural_report.py -q` green, with the last two files unchanged, and `python scripts/check.py --fast` green

- [x] **T05** Items against the corpus, and `offshore-rag eval check`
  - AC: AC-004-01, AC-004-02, AC-004-03
  - Files: `src/offshore_rag/evaluation/store.py`, `src/offshore_rag/evaluation/matching.py`, `src/offshore_rag/evaluation/run.py` (`run_check`), `src/offshore_rag/cli.py`, `tests/unit/test_matching.py`
  - Test first: `tests/unit/test_matching.py` — each cause of a mismatch; a passage with other white space matches; a passage that starts in the middle of a word does not; a run repeated on the page gives several occurrences
  - Done when: `python -m pytest tests/unit/test_matching.py tests/evaluation/test_eval_check.py -q` and `python scripts/check.py --fast` green

- [x] **T06** Rank at which a passage is found
  - AC: AC-004-05, AC-004-07
  - Files: `src/offshore_rag/evaluation/matching.py`, `src/offshore_rag/evaluation/store.py` (chunks of the golden documents and of those with the same hash), `tests/unit/test_matching.py`
  - Test first: `tests/unit/test_matching.py` — whole in one chunk; split between two; parts in overlapping chunks; one part missing; a word removed by the strategy; a document with the same hash at another URL; parts of two different occurrences do not add up to one
  - Done when: `python -m pytest tests/unit/test_matching.py -q` and `python scripts/check.py --fast` green

## H3 — Statistics, shared ranking and metrics
- Agent: implementer
- Model: opus
- Context: `spec.md#Definitions` `plan.md#Shared ranking` `plan.md#Metrics` `plan.md#Statistics` `plan.md#Package layout` `docs/adr/0006-retrieval-evaluation-method.md#Decision`

- [x] **T07** Bootstrap interval and exact sign-flip test
  - AC: AC-004-04, AC-004-06, AC-004-10
  - Files: `src/offshore_rag/evaluation/stats.py`, `tests/unit/test_eval_stats.py`
  - Test first: `tests/unit/test_eval_stats.py` — the same seed gives the same interval; equal scores give zero width; the interval of a known case; the p-value equal to full enumeration on small random sets of fractions; 2/64 for six equal changes; 1 when all the differences are zero; the sign of the difference does not change the p-value
  - Done when: `python -m pytest tests/unit/test_eval_stats.py -q` and `python scripts/check.py --fast` green

- [x] **T08** `run_search` split into `find_candidates` and `order_candidates`
  - AC: AC-004-04
  - Files: `src/offshore_rag/retrieval/search.py`, `tests/unit/test_shared_ranking.py`
  - Test first: `tests/unit/test_shared_ranking.py` — both functions give the order of `run_search` for the same request, with reranking on and off; the first ten results are the same with the limit at 10 and at `SEARCH_CANDIDATES`
  - Done when: `python -m pytest tests/unit/test_shared_ranking.py tests/unit/test_search_unit.py tests/unit/test_search_output.py tests/unit/test_cli_search.py tests/retrieval -q` green, with the existing files unchanged, and `python scripts/check.py --fast` green

- [x] **T09** Metrics per question and causes of a miss
  - AC: AC-004-04, AC-004-05, AC-004-06, AC-004-07
  - Files: `src/offshore_rag/evaluation/metrics.py`, `tests/unit/test_eval_metrics_unit.py`
  - Test first: `tests/unit/test_eval_metrics_unit.py` — hand-worked recall and MRR with several passages, found at 10 and at 11, and none found; equal text stops at the first result that does not fit and notes when the results run out; each cause, a passage cut by the fusion included; a question with passages of several document types
  - Done when: `python -m pytest tests/unit/test_eval_metrics_unit.py -q` and `python scripts/check.py --fast` green

## H4 — Evaluation run and report
- Agent: implementer
- Model: opus
- Context: `spec.md#Definitions` `plan.md#Shared ranking` `plan.md#Metrics` `plan.md#Statistics` `plan.md#Evaluation run` `plan.md#Thresholds file` `plan.md#Package layout` `plan.md#CLI and exit codes` `plan.md#Report format`

- [x] **T10** `run_retrieval_evaluation`
  - AC: AC-004-03, AC-004-04, AC-004-07, AC-004-08, AC-004-09
  - Files: `src/offshore_rag/evaluation/run.py`, `src/offshore_rag/evaluation/store.py` (fingerprint and strategy parameters), `tests/unit/test_eval_run.py`
  - Test first: `tests/unit/test_eval_run.py` — order of the checks, with no model loaded before they all pass; each model loaded once; an item that does not match is left out of both strategies; one chunk without an embedding is fatal; a model failure names the item id and not the question
  - Done when: `python -m pytest tests/unit/test_eval_run.py -q` and `python scripts/check.py --fast` green

- [x] **T11** Report, notices and summary
  - AC: AC-004-03, AC-004-04, AC-004-06, AC-004-07, AC-004-08, AC-004-10, AC-004-11
  - Files: `src/offshore_rag/evaluation/report.py`, `tests/unit/test_eval_report_unit.py`
  - Test first: `tests/unit/test_eval_report_unit.py` — the JSON has the shape of the plan; each notice under its condition; threshold below, equal, above and not set, and not applied to an incomplete report; a comparison that is not significant never says "equal"; commit and modified flag from a checkout, and `null` outside one; no question in the JSON or the summary
  - Done when: `python -m pytest tests/unit/test_eval_report_unit.py -q` and `python scripts/check.py --fast` green

- [x] **T12** `offshore-rag eval retrieval`, README and ADR status
  - AC: AC-004-02, AC-004-03, AC-004-04, AC-004-05, AC-004-06, AC-004-07, AC-004-08, AC-004-09, AC-004-10, AC-004-11
  - Files: `src/offshore_rag/cli.py`, `tests/unit/test_cli_eval.py`, `README.md` (the three commands, with no quality figure yet), `docs/adr/0006-retrieval-evaluation-method.md` (accepted, with the approval date of the spec)
  - Test first: `tests/unit/test_cli_eval.py` — exit codes 0, 1 and 3; no report file after a fatal error; no question in the logs; output redirected with a non-UTF-8 encoding does not fail
  - Done when: `python -m pytest tests/unit/test_cli_eval.py tests/evaluation -q` and `python scripts/check.py --all` green

### Details settled with the acceptance tests
The plan left these open. They change no criterion.
- `load_items(path, *, reviewed)` and `load_thresholds(path)` take the path; the commands pass the fixed ones. A level of 0 or 1 is rejected.
- Report: `duration_ms` at the top level is the total time of the run (AC-004-10). The keys of `recall_at_10_by_stage` are `lexical`, `semantic`, `fused` and `reranked`. The metric keys are `recall_at_5`, `recall_at_10`, `mrr_at_10` and `recall_at_equal_text`.
- `found_ranks` has the real rank, also beyond 10, and `null` for a passage that is never found. `missed[].passage` counts from 1. `median_words_first_10` is the median over the questions of the total words of their first ten results.
- `manifest_not_stored` and `stored_not_in_manifest` are lists of source URLs. A document stored with a hash other than the pinned one is only in the first.
- `zero_width_interval` is about the metrics and stages of a whole strategy and names them. An interval of one document type does not trigger it, because a type with one question always has zero width.
- With an incomplete report, `threshold.reached` is `null` and `threshold_not_applicable` appears, whether or not a threshold is set.
- An item with one passage that does not match is left out whole and listed once.
- `eval check` and `eval retrieval` read the corpus in one snapshot, so a concurrent `ingest` cannot change it between two reads.

## Corpus, golden set and first report
Loose tasks on the workstation, in this order, after H4. Each names who does it. Green gates do not show that they were done: the PR states the result of each one.

- [x] **T13** Complete the corpus and commit its manifest
  - AC: AC-004-10, AC-004-12
  - Who: the main session, after the user agrees to the download from bsee.gov
  - Context: `plan.md#Real run` `plan.md#Pinned manifest`
  - Files: `corpus/manifest.jsonl`
  - Test first: none (data); the commands are tested in T03 and in specs 001 to 003
  - Done when: `offshore-rag ingest` has run on the full listing and its failures are listed for the PR; `offshore-rag rechunk` and `offshore-rag embed` leave no chunk of either strategy without an embedding; `offshore-rag pin-manifest` has run, and the only entries it lists are documents that could not be downloaded

- [x] **T14** Sample the documents and draft the candidates
  - AC: AC-004-01
  - Who: the main session
  - Context: `spec.md#Data and provenance` `plan.md#Golden files` `plan.md#Real run`
  - Files: `eval/candidates/README.md` (seed, order of the documents, rules for the questions), `eval/candidates/*.toml`
  - Test first: none (data)
  - Done when: `offshore-rag eval check eval/candidates` exits with 0 and counts 20 district, 15 panel and 15 Safety Alert questions; every candidate has a comment with the link to its PDF page; none was drafted from `search` results or holds the name, telephone number or e-mail address of a person

- [x] **T15** Review the candidates and commit the golden set
  - AC: AC-004-01, AC-004-02
  - Who: **the user**. No agent moves, copies or edits files in `eval/golden/`. The main session drafts replacements for the rejected candidates, from the next documents in the order
  - Files: `eval/golden/*.toml`
  - Test first: none (data)
  - Done when: `offshore-rag eval check` exits with 0 and `python -m pytest tests/evaluation/test_repository_files.py -q` is green, with the golden set committed before any run of `offshore-rag eval retrieval` on it

- [x] **T16** First evaluation, threshold and measured figures
  - AC: AC-004-04, AC-004-06, AC-004-07, AC-004-11
  - Who: the main session runs the evaluation; **the user** sets the threshold in `eval/thresholds.toml`
  - Context: `plan.md#Real run` `plan.md#Report format` `plan.md#Risks`
  - Files: `eval/reports/`, `eval/thresholds.toml`, `README.md`
  - Test first: none (measurement)
  - Done when: `offshore-rag eval retrieval` exits with 0 on the committed golden set, twice, with the same figures; the second report shows the threshold and is committed in `eval/reports/`; every figure in the README is in that report, with its interval; `python scripts/check.py --all` green

## Verification fixes
Confirmed findings from `/sdd-verify`, as loose T90+ tasks. Each may carry its own `Context`.

- [x] **T90** A chunk is located after the end of the previous one (done before H3)
  - AC: AC-004-05
  - Files: `src/offshore_rag/ingestion/word_stream.py`, `src/offshore_rag/evaluation/store.py` (chunk parameters), `tests/unit/test_word_stream.py`, `tests/unit/test_matching.py`
  - Test first: `tests/unit/test_word_stream.py` — without overlap, a chunk whose text is also inside the previous chunk is placed after it; with overlap, chunks that share words keep their places, and one shorter than the overlap is still located; two chunks with the same text get different places
  - Done when: `python -m pytest tests/unit/test_word_stream.py tests/unit/test_matching.py tests/unit/test_structural_report_unit.py tests/ingestion/test_structural_report.py tests/evaluation/test_eval_check.py -q` green, with the tests of the structural report unchanged, and `python scripts/check.py --fast` green; on the local corpus every chunk is located and every `structure_aware` chunk begins where the previous one ends
  - Context: `plan.md#Passage matching`
  - Why: H2 followed the first version of the plan, which searched after the start of the previous chunk. Chunk 5 of `cox-wd-109-cox-a-06-apr-2022.pdf` repeats a sentence of chunk 4 and was placed inside it, so a quote that joins it to the text around it could be a false miss. It is 1 of 10,774 `structure_aware` chunks.

- [ ] **T93** The passages of the new `panel-007` are corrected (medium, low effect on the figures; found by `reviewer` and `eval-auditor`)
  - AC: AC-004-01, AC-004-04
  - Who: the main session drafts the list in `eval/candidates/`; **the user** reviews it and puts it in `eval/golden/`; the main session measures again
  - Files: `eval/candidates/panel-007.toml`, `eval/candidates/README.md`, `eval/golden/panel-007.toml` (the user), `eval/reports/`, `README.md`
  - Test first: none (data)
  - Done when: `offshore-rag eval check` exits with 0 with 50 questions; `offshore-rag eval retrieval` has run on the committed set, its report is in `eval/reports/`, and every figure in the README is in that report; `python scripts/check.py --all` green
  - Why: a sentence of page 44 gives the answer and was not listed; the passage about the Wilden pump is cut by the end of the page and does not answer alone. The question does not change, and the threshold stays at 0.736.

- [x] **T92** `panel-007` does not list every passage that answers it (medium, found by `eval-auditor`)
  - AC: AC-004-01, AC-004-04
  - Who: the main session drafts the replacement in `eval/candidates/`; **the user** reviews it and puts it in `eval/golden/`; the main session measures again
  - Files: `eval/candidates/panel-007.toml`, `eval/candidates/README.md`, `eval/golden/panel-007.toml` (the user), `eval/reports/`, `README.md`
  - Test first: none (data)
  - Done when: `offshore-rag eval check` exits with 0 and counts 20 district, 15 panel and 15 Safety Alert questions; `offshore-rag eval retrieval` has run on the committed set, its report is in `eval/reports/`, and every figure in the README is in that report; `python scripts/check.py --all` green
  - Why: Safety Alert 288 (`sa-288-pdf.pdf`, page 1) answers the question and is of another type, and the third passage is also on pages 21 and 23 of the report. The replacement was drafted without running `search` on it. The threshold stays at 0.736: it is not lowered.

- [x] **T91** `build-manifest` skips a detail page that does not exist (blocks T13)
  - AC: AC-004-10 (the full listing is the corpus measured); extends the behaviour of AC-001-01, which already skips and lists a detail page without a PDF
  - Files: `src/offshore_rag/ingestion/build.py`, `src/offshore_rag/cli.py`, `tests/ingestion/test_manifest_build.py` (tests added, none changed)
  - Test first: `tests/ingestion/test_manifest_build.py` — a detail page that answers 404 or 410 is skipped, named in the output with its cause, requested once, and the rest of the manifest is written; any other failure of a detail page (403, 5xx after the retries), and a 404 of a listing page, still ends the command with the fatal code and writes no manifest
  - Done when: `python -m pytest tests/ingestion/test_manifest_build.py tests/ingestion/test_manifest_validation.py tests/unit/test_http_client.py -q` and `python scripts/check.py --fast` green
  - Context: `plan.md#Pinned manifest` `plan.md#Real run`
  - Why: the row of Safety Alert 363 in the BSEE listing links to a malformed address of another PDF, which answers 404. It is 1 of 619 rows and it ended the whole command. Agreed with the user on 2026-12-30.
