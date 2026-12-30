# 004 — Technical plan

## Design
A new package, `offshore_rag/evaluation/`, and three commands: `eval check` validates candidates or the golden set, `eval retrieval` measures both strategies, and `pin-manifest` records the content hashes in the manifest. No table changes and no new dependency.

```
pin-manifest   : manifest + stored documents → manifest with hashes
eval check     : item files → validate → database → match passages with the stored pages → summary
eval retrieval : golden set, thresholds, manifest → database → coverage → match passages → load models
                 → for each strategy and question: the ranking of `search` → rank of each passage
                 → metrics, intervals, paired test → report under data/reports/ + summary
```

How relevance is recorded and which statistics are used is decided in ADR-0006.

### Golden files
One TOML file per item: `eval/candidates/<id>.toml`, moved to `eval/golden/` when it is accepted. Accepting an item is moving a file and adding two fields. `tomllib` is in the standard library, and TOML comments can carry notes for the curator, such as the link to the PDF page.

```toml
id = "district-007"
question = "…"
reviewed_by = "…"          # golden items only
reviewed_at = 2027-01-10   # golden items only
# unsupported = true       # in place of passages
# reference_answer = "…"   # optional, for R4

[[passages]]
source_url = "https://…"
sha256 = "…"
page = 3
text = "…"                 # at most 40 words
```

`load_items(path, reviewed)` in `evaluation/golden.py` reads one file or every `*.toml` of a directory, in id order, and raises `GoldenSetError` with **all** the problems, each with its file and item id (AC-004-02). Besides the cases of the spec, invalid TOML, a wrong type and an unknown key are malformed: a misspelled key would otherwise be ignored in silence. Two questions are the same when they are equal without case and extra white space.

An item needs the review fields when its path is inside `eval/golden/`. The paths are fixed and relative to the working directory, like `data/`.

The content hash of the set is the sha256 of the parsed items as canonical JSON, in id order. Line endings and comments do not change it.

### Passage matching
`evaluation/matching.py` works with word positions: (page, index of the word on that page), where words are the page text split on white space.

1. **Item against corpus.** The document is looked up by source URL and its hash is compared. The words of the passage must be a contiguous run of the words of that page. If the run appears more than once on the page, each one is an occurrence and any of them counts. The cause of a mismatch is `document_not_stored`, `hash_mismatch` or `passage_not_on_page`.
2. **Chunk positions.** For the documents of the golden set, and every other document with the same hash, each chunk is located in the words it was cut from. This is what the structural report does today with `_stream` and `_locate`: the kept words for `structure_aware` when the structure is recognized, and all the words otherwise. That code moves to `ingestion/word_stream.py`, and both use it. Each chunk is searched after the end of the previous one, minus the `overlap` in the parameters of its strategy (40 words for `fixed_words`, none for `structure_aware`), and always after its start. Two chunks with the same text then get different positions, and a chunk whose text is also inside the previous one is not placed there. Checked on the local corpus: all 16,291 chunks of both strategies are located, and every `structure_aware` chunk begins right where the previous one ends.
3. **Found rank.** The rank of a passage in a list of chunk ids is the first k at which the union of positions of the first k chunks contains one whole occurrence. This single rule covers the whole, split and same-file cases of AC-004-05. A passage with any word removed by a strategy is never complete, so it is a miss.

A chunk that cannot be located means that the chunk set does not match the stored pages. The evaluation then ends with the fatal code and names `rechunk` (AC-004-09).

### Shared ranking
`run_search` is split so that the evaluation measures the same code and not a copy (AC-004-04):
- `find_candidates(store, request, embedder, timed)`: query embedding, both rankings, fusion and the chunks;
- `order_candidates(candidates, reranker, timed)`: reranking, or the fusion order when it is off.

`run_search` calls both and keeps its interface, output, log and order of operations. Its tests do not change. The evaluation loads each model once, checks coverage once per strategy, and calls the same two functions for every question.

**Limit.** The evaluation asks for `max(SEARCH_CANDIDATES, 10)` results. That is the number of candidates `search` uses with its default limit of 10, so the first ten results are identical and the rest of the list is available for the equal-text measure. A larger limit would change the ranking.

### Metrics
`evaluation/metrics.py`, pure functions. Per question, as exact fractions:
- recall@5, recall@10 and MRR@10, from the found ranks;
- recall at equal text: k is the number of leading results whose words add up to at most 2,500. Reading stops at the first result that does not fit;
- recall@10 of the lexical, semantic, fused and reranked lists.

A question belongs to the document type of its passages, or to `several`.

**Cause of a miss at 10** (AC-004-07):

| Cause | Condition |
|---|---|
| `in_no_chunk` | all the chunks of the strategy together do not hold a whole occurrence |
| `not_a_candidate` | the lexical and semantic candidates together do not hold one |
| `ranked_lower` | they do. It includes passages cut by the fusion, which keeps 50 |

`embedded_in_part` is true when a chunk that holds part of the passage was over the input limit of the embedding model.

### Statistics
`evaluation/stats.py`, standard library only (ADR-0006):
- **Interval:** percentile bootstrap of the mean, 10,000 resamples of the questions, fixed seed. The series of one group of questions share the resamples. For the comparison, the per-question differences are resampled.
- **Paired test:** exact two-sided sign-flip test on the per-question differences. The differences are fractions, so the whole distribution is computed as sums of integers. It has no random part and works for any number of questions.
- The difference is always `structure_aware` minus `fixed_words`.

### Evaluation run
`run_retrieval_evaluation` in `evaluation/run.py`, in this order. Any failure ends the run, and the report is written only at the end, so a fatal run never leaves one (AC-004-09).
1. Golden set, thresholds and manifest, before the database (AC-004-02, AC-004-09). A set with only unsupported questions stops here (AC-004-08).
2. Database reachable and migrated, with the existing `_migrated_database`.
3. One `snapshot()` for every read of the run, so a concurrent `ingest` cannot mix two corpora.
4. Coverage of both strategies with the check of `search`, and in addition any chunk without an embedding is fatal.
5. Match the items. Those that do not match are left out of **both** strategies. If none is left, fatal (AC-004-03).
6. Load the models, then every question with each strategy.
7. Metrics, comparison, threshold, report, summary.

### Pinned manifest
`pin-manifest` fills the empty `sha256` of each manifest entry with the hash of the stored document with that URL, and rewrites the file with the existing `write_manifest` (AC-004-12). It never replaces a hash that is already there: a different one is listed. `ingest` already rejects a download that differs from a pinned hash (`hash_mismatch`, AC-001-03), so no change is needed there. Taking in a PDF that BSEE replaced on purpose starts with `build-manifest`, which leaves the hashes empty.

## Data model
No migration. The evaluation only reads: `documents` (URL, type, hash), `pages`, `chunks` and `chunk_embeddings.truncated`.

Three kinds of file are added to the repository: the items, `eval/thresholds.toml` and `corpus/manifest.jsonl`.

### Thresholds file
```toml
[significance]
level = 0.05

[retrieval.fixed_words]
# recall_at_10 = …   # set by a person after the first report
```
The level must be between 0 and 1, and the threshold from 0 to 1. An unknown key is an error, because a misspelled threshold would look like "none is set". The threshold is reached when the measured mean is equal or higher.

## Contracts

### Package layout
| Path | Change |
|---|---|
| `src/offshore_rag/evaluation/golden.py` | new: `GoldenItem`, `Passage`, `GoldenSet`, `load_items`, `GoldenSetError` |
| `src/offshore_rag/evaluation/thresholds.py` | new: `Thresholds`, `load_thresholds`, `ThresholdsError` |
| `src/offshore_rag/evaluation/store.py` | new: `EvaluationStore`, the SQL of this spec |
| `src/offshore_rag/evaluation/matching.py` | new: item against corpus, chunk positions, found rank |
| `src/offshore_rag/evaluation/metrics.py`, `stats.py` | new: pure functions |
| `src/offshore_rag/evaluation/run.py` | new: `run_check`, `run_retrieval_evaluation`, `EvaluationError` |
| `src/offshore_rag/evaluation/report.py` | new: report, JSON, summary, code version |
| `src/offshore_rag/ingestion/word_stream.py` | moved from `structural_report.py`, which imports it |
| `src/offshore_rag/ingestion/manifest.py` | `pin_hashes(entries, stored)` |
| `src/offshore_rag/retrieval/search.py` | `run_search` split in two shared functions |
| `src/offshore_rag/cli.py` | `eval check`, `eval retrieval`, `pin-manifest` |
| `eval/thresholds.toml`, `eval/candidates/README.md` | new: the level; the sample and the rules for the questions |
| `README.md` | the new commands; the measured figures, with their report |

### CLI and exit codes
| Command | Exit codes |
|---|---|
| `offshore-rag eval check [PATH]` | default `eval/golden`. 0 every item matches; 3 some do not, each listed with its cause; 1 missing, empty or malformed files, database unreachable or not migrated, empty corpus |
| `offshore-rag eval retrieval` | 0 complete report; 3 report without the items that no longer match; 1 every fatal case |
| `offshore-rag pin-manifest` | 0 every entry has the hash of its stored document; 3 some entries are not stored or have another hash, each listed; 1 manifest missing or malformed, database unreachable or not migrated (the file is not touched) |

`eval` is a command group so that R4 can add its own command. The strategies are fixed to the two of this spec; 005 changes the list. `eval retrieval` uses `SEARCH_RERANK` and `SEARCH_CANDIDATES` as `search` does.

### Report format
`data/reports/retrieval-eval-<UTC timestamp>.json`, written with the existing `write_json_report`, which never overwrites a file.

```json
{
  "generated_at": "…", "duration_ms": 0, "complete": true,
  "notices": [{"code": "…", "message": "…"}],
  "measured": {
    "golden_set": {"sha256": "…", "items": 50, "evaluated": 50, "unsupported": 0},
    "corpus": {"documents": 0, "fingerprint": "…", "manifest_not_stored": [], "stored_not_in_manifest": []},
    "strategies": {"fixed_words": [{"size": 250, "overlap": 40}]},
    "embedding": {"model": "…", "revision": "…", "text_form": "…"}, "reranker": {"model": "…", "revision": "…"},
    "search": {"rerank": true, "candidates": 50, "rrf_constant": 60},
    "code": {"version": "…", "commit": "…", "modified": false},
    "statistics": {"seed": 0, "resamples": 10000, "confidence": 0.95, "equal_text_words": 2500}
  },
  "left_out": [{"id": "…", "source_url": "…", "cause": "hash_mismatch"}],
  "strategies": {"fixed_words": {
    "metrics": {"recall_at_10": {"mean": 0, "low": 0, "high": 0, "questions": 50}},
    "recall_at_10_by_doc_type": {}, "recall_at_10_by_stage": {},
    "missed": [{"id": "…", "passage": 1, "cause": "ranked_lower", "embedded_in_part": false}],
    "short_result_share": 0, "median_words_first_10": 0, "ran_out_of_results": 0,
    "questions": [{"id": "…", "found_ranks": [3], "first_results": [4711]}],
    "durations_ms": {}
  }},
  "comparison": {"difference": "structure_aware - fixed_words", "level": 0.05,
    "recall_at_equal_text": {"primary": true, "mean": 0, "low": 0, "high": 0, "p_value": 1, "significant": false,
                             "fixed_words_better": 0, "structure_aware_better": 0}},
  "threshold": {"strategy": "fixed_words", "metric": "recall_at_10", "value": null, "measured": {}, "reached": null}
}
```
- `corpus.fingerprint` is the sha256 of the sorted lines "source URL, content hash". A document stored with a hash other than the pinned one counts as `manifest_not_stored`.
- `code.commit` and `code.modified` come from `git`, when the package runs from a checkout. Otherwise they are `null`; the package version alone never changes.
- `first_results` holds the chunk ids of the first ten results, to compare with `search`. They are only valid in the database that was measured.
- `duration_ms` at the top level is the whole run. The one of each strategy has the time per search stage.
- Times and dates are the only fields that change between two equal runs (AC-004-10).

**Notices**, printed in the summary and listed in the report: `multi_incident_not_measured` (always), `unsupported_not_measured`, `incomplete`, `zero_width_interval`, `rerank_off`, `no_difference_shown`, `no_threshold`, `threshold_not_applicable` (incomplete report).

**Logs:** one `evaluation.completed` event with counts and durations. No question is logged. A `ModelError` or a database error in the middle of the run names the item id.

### Test support
`tests/support/evaluation.py`: writes item files, thresholds and a manifest in the temporary working directory, and inserts documents **with their pages** and with chosen cuts for each strategy. The existing `add_document` inserts no pages. The models are the doubles of `tests/support/models.py`. All the questions are invented and about the fixtures.

## Test strategy
Acceptance tests live in `tests/evaluation/` and run the CLI in process.

| AC | Layer | Test |
|---|---|---|
| AC-004-01 | integration (Postgres) | candidates and golden items that match: exit 0, counts per type, passages and unsupported; a passage with other line breaks matches, one with a changed word does not; loaders that fail if called; no file written |
| AC-004-02 | CLI, no database + unit | one case per kind of malformed item, and a set with several problems: all named, exit 1, a closed-port `DATABASE_URL` that must not appear, no report; missing and empty directory; candidates present: the message says so; the repository's own `eval/golden/` and `eval/thresholds.toml` are validated, and the test passes when there is no golden set |
| AC-004-03 | integration (Postgres) | one item per cause among valid ones: left out of both strategies, listed, `complete` false, exit 3; none matches: exit 1, no report; `eval check` lists the same |
| AC-004-04 | integration (Postgres) + unit | small set with ranks chosen through the reranker double: several passages, none found, found at 10 and at 11; figures equal to hand-worked ones; `first_results` equal to `search --json` for each question and strategy, with reranking on and off; all scores equal gives the notice; unit: bootstrap against a known case, seed, resampling by question |
| AC-004-05 | integration (Postgres) + unit | whole, split in two chunks at ranks 2 and 7 (found at 7), only one part returned (miss), removed page header of a synthetic Form 2010 (miss, question kept), same words in another document, same hash at another URL; unit: repeated run on a page, two chunks with the same text |
| AC-004-06 | integration (Postgres) + unit | set where one strategy finds 8 of 8 and the other none: significant, right sign; identical rankings: 0, p = 1, "did not show a difference"; median words and exhausted lists; unit: the exact test against full enumeration and against p = 2/64 for six equal changes |
| AC-004-07 | integration (Postgres) | a passage found only by one search; one passage per cause, including one cut by the fusion; `embedded_in_part` with a small-limit double; share of short results; reranking off leaves the stage out and says so |
| AC-004-08 | integration (Postgres) + CLI | supported and unsupported items: same figures as without the unsupported ones, count and notice; only unsupported: exit 1, no report |
| AC-004-09 | CLI + integration (Postgres) | one case per cause: exit 1, cause and fix named, no password, no new report and the earlier one with the same bytes; a model that fails on the last question; one chunk without an embedding; a stored chunk that is not in its pages; missing and malformed thresholds and manifest |
| AC-004-10 | integration (Postgres) | two runs equal except for times; every field of `measured` present; a changed question changes the hash of the set, a changed document changes the fingerprint; no question in the report, the output or the logs |
| AC-004-11 | integration (Postgres) | threshold below, equal and above the value, none set, incomplete report; exit code unchanged |
| AC-004-12 | integration (Postgres) + unit | hashes filled, other fields equal, second run byte-identical; entry not stored and entry with another hash: listed, unchanged, exit 3; closed port and malformed manifest: exit 1, file untouched |

The existing tests of `search` and of the structural report are the safety net of the two refactors, and they are not edited.

## Evaluation impact
Nothing that `search` returns changes: `run_search` is only split. This spec produces the **first** measurement, so there is no baseline to compare with.

### Real run
Before the PR, on the workstation, in this order. Tests with doubles do not replace it.
1. **Corpus.** `build-manifest`, `ingest`, `rechunk` with both strategies, `embed`, `pin-manifest`. The missing Safety Alerts are downloaded from bsee.gov at one request per second. The user is asked before this download. `DATA_DIR` points at the existing data folder, because a worktree has its own empty one.
2. **Sample.** Per document type, documents ordered by `md5(seed || source_url)`, with the seed and the resulting order recorded in `eval/candidates/README.md`. One question per document. A rejected candidate is replaced by the next document in the order.
3. **Candidates.** Drafted from the stored pages and never from `search`. `eval check` passes on them before the user sees them.
4. **Curation** by the user, who moves the files. Commit of the golden set **before** the first run.
5. **`eval retrieval`.** About 5 minutes for 50 questions: ten generic queries, not golden ones, took 1.7 to 6.4 s per search on the CPU, almost all of it reranking.
6. The report is copied to `eval/reports/` and committed. The user sets the threshold, and a second run shows it applied.

`eval-auditor` takes part in `/sdd-verify`.

## Risks
- **Few questions.** With 50 questions, only large differences will be significant. The report never turns "not shown" into "equal".
- **Equal text depends on the number of candidates.** If 50 candidates held fewer than 2,500 words, a strategy with short chunks would be measured with less text. On the ten generic queries, 50 `structure_aware` results held 6,981 to 10,201 words, and the cut fell after 12 to 19 results, against 10 for `fixed_words`. `ran_out_of_results` shows it if it happens.
- **Passages that hold form noise.** A quote that includes a page header or number line can never be complete in `structure_aware`, which removes it. The rules for the questions exclude such quotes, and `in_no_chunk` makes any that remain visible.
- **Incomplete lists of passages.** If the same fact is also in another document, a correct result counts as a miss. The questions are chosen so that a person can list all the passages, and the user reviews this point in each candidate.
- **Agents draft and a person accepts.** A quick review would leave the agent's judgement as the reference. One file per item, with the link to the page, keeps the review short but real.
- **Ties depend on chunk ids**, which change when the corpus is rebuilt. Two databases built from the same manifest can differ in the order of exact ties.
- **CI is green without a golden set.** The tasks and the PR list the human steps, with their state.
- **The hooks do not stop a shell copy into `eval/golden/`.** The rule holds anyway (constitution §6), and the fix belongs on a `harness/` branch.

## Open points for the spec
Found while planning and added to the draft:
- **P1.** Two more fatal causes in AC-004-09: a missing or malformed manifest, because the report has to say which of its documents are not stored, and chunks that do not match the stored pages, because a passage could not be located in them.
- **P2.** AC-004-12, for the command that records the hashes. Question 9 needs it, and no existing command does it.

## ADRs
- **ADR-0006 (proposed):** relevance as quoted passages matched by word position; percentile bootstrap by question; exact sign-flip test for paired comparisons.
