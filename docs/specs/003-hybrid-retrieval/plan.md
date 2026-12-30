# 003 — Technical plan

## Design
A new package, `offshore_rag/retrieval/`, and three commands: `embed` builds embeddings, `search` queries, and `models download` fetches the model files. Vectors and the full-text index live in the existing Postgres. `ingest` and `rechunk` do not change (AC-003-02).

```
models download : pinned model files → local cache                                        (the only command that downloads models)
embed  : stored chunks without a current embedding → embedding model → chunk_embeddings → summary
search : validate → database → coverage check → load models ─┬→ lexical ranking  ─┐
                                                              └→ semantic ranking ─┴→ fusion → reranking → output
```

The models and the runtime are chosen in ADR-0004; exact vector search, any-word full-text search and rank fusion in ADR-0005.

### Searchable text
The text used for the lexical index, the embedding and the reranking is the same: the section label, a space, and the chunk text. It is defined once, in the SQL function `chunk_search_text(section, text)`, and Python reads it from the database, so the searches cannot drift apart (AC-003-07). Displayed text always comes from `chunks.text`.

Three label values are markers of the chunker and not words of the report: `preamble`, `alert` and `structure_not_recognized`. They are left out of the searchable text. Otherwise a query with "structure" would match every document whose structure was not recognized, and "alert" would match whole alerts for the wrong reason. `acronyms` stays, because it is the real title of that section (spec question 12).

### Embedding build
`run_embed(store, strategies, load_embedder)` in `retrieval/embed.py`:
1. Fail if a requested strategy has no chunks, before loading the model (AC-003-10). The default is every strategy with stored chunks.
2. Get or create the row of the current embedding configuration: model, revision and `TEXT_FORM` (a constant, `label+text/1`, changed whenever `chunk_search_text` changes).
3. Select the chunks with no embedding for that configuration, shortest first, so that a batch holds similar lengths. If there are none, finish without loading the model (AC-003-02).
4. Embed in batches of 32. Each batch is stored in its own transaction, so an interruption loses at most one batch (AC-003-02, AC-003-11).
5. Read the summary from the database, not from the run: chunks over the input limit stay listed on later runs (AC-003-03), and documents without chunks of the strategy are listed (AC-003-01).

A replaced document or a rebuilt chunk set deletes its chunks, and the foreign key deletes their embeddings (AC-003-02). Embeddings of another configuration are left in place and never read by `search`.

### Search
`run_search(store, request, load_embedder, load_reranker)` in `retrieval/search.py`, in this order:
1. **Validate** the query, the limit and the strategy, before the database and the models (AC-003-09).
2. **Connect** and check migrations with the existing `_migrated_database` helper (AC-003-12). All reads share one `REPEATABLE READ` transaction, so a concurrent `ingest` cannot mix old and new chunks in one result.
3. **Coverage check** (AC-003-10), in this order: empty corpus, no chunks for the strategy, embeddings only from another configuration, no embeddings, partial embeddings. Only the last one continues, with a warning.
4. **Load both models** (only the embedding model when reranking is off). A failure here or later is fatal (AC-003-11).
5. **Lexical ranking:** the `SEARCH_CANDIDATES` best chunks by `ts_rank` over the any-word query.
6. **Semantic ranking:** the `SEARCH_CANDIDATES` nearest chunks by cosine distance.
7. **Fusion:** RRF with constant 60. Ties: chunk id (AC-003-05, AC-003-06).
8. **Reranking** of the first `SEARCH_CANDIDATES` fused chunks. Ties: fusion order (AC-003-06).
9. Cut to the limit and add the notices.

The candidate count is `max(SEARCH_CANDIDATES, limit)`, 50 by default. `found_by` says in which candidate lists a chunk is: a chunk that is 300th in the semantic ranking counts as found by lexical search only.

The any-word query comes from Postgres itself: `replace(plainto_tsquery('english', split_joined_words($1))::text, ' & ', ' | ')::tsquery`. Lexemes never contain spaces, so the replacement only touches operators, and the user's text is always a parameter. `split_joined_words` is applied to the query and to the index alike (ADR-0005).

### Notices
Each notice has a code and a sentence. They are printed above the results, and in the `notices` list of the JSON output.

| Code | When | AC |
|---|---|---|
| `passages_not_answer` | always | AC-003-08 |
| `no_lexical_match` | the lexical ranking is empty; the results are only the nearest passages by meaning | AC-003-08 |
| `query_truncated` | the query is over the embedding model's limit | AC-003-03 |
| `rerank_off` | reranking is off | AC-003-06 |
| `rerank_truncated` | some query and chunk pairs were cut by the reranking model, with their number | none (ADR-0004) |
| `partial_embeddings` | chunks without a current embedding, with the number of chunks and documents | AC-003-10 |

### Model loading
`retrieval/local_models.py` is the only module that imports `sentence_transformers`, inside its functions. It sets `HF_HUB_OFFLINE` and `HF_HUB_DISABLE_TELEMETRY` before the import and loads with the pinned `revision` and `local_files_only=True`, so chunks and queries stay on the machine. `download_models()` is the exception: it runs online and fetches only the weights, tokenizer and configuration files of the two pinned commits.

- Device: the GPU when PyTorch sees one, otherwise the CPU. Always 32-bit floats: 16-bit is a known source of invalid values on GTX 16xx cards.
- An input is over the limit when its token count without truncation exceeds the model's maximum length.
- Every vector is checked for its dimension and for non-finite values before it is stored or used.
- Any exception of the library while loading or running becomes a `ModelError` with the model, the stage and the reason. Missing package or files: the message names the command that fixes it.
- After loading, every file of the pinned commit must be on the machine. Without some of them the library builds a different model and does not complain.

### Output
- **Text:** the notices, then one block per result (rank, document type, pages, URL, chunk id, strategy, label, `found by`, full text). Standard output is set to UTF-8, because report text has bullets and quotes that the default Windows encoding of a redirected output rejects.
- **`--json`:** the document of *JSON output*, and nothing else on standard output.
- **Logs** (standard error): one `search.completed` event with counts and durations. The query is never logged. There is a test for this.

## Data model

### Migration 0003
`src/offshore_rag/db/migrations/0003_retrieval.sql`:
```sql
CREATE EXTENSION IF NOT EXISTS vector WITH SCHEMA public;

CREATE FUNCTION chunk_search_text(section text, body text) RETURNS text
LANGUAGE sql IMMUTABLE PARALLEL SAFE AS $$
    SELECT CASE
        WHEN section IS NULL OR section IN ('preamble', 'alert', 'structure_not_recognized') THEN body
        ELSE section || ' ' || body
    END
$$;

CREATE FUNCTION split_joined_words(body text) RETURNS text
LANGUAGE sql IMMUTABLE PARALLEL SAFE AS $$
    SELECT regexp_replace(body,
        '(?<=[[:alpha:]]{2})[/.]+(?=[[:alpha:]])'      -- galley/diner, fell.A
        || '|(?<=[[:alpha:]])[/.]+(?=[[:alpha:]]{2})'  -- a.m.The
        || '|(?<=[[:digit:]])[.]+(?=[[:alpha:]]{2})'   -- 3.Rosebud
        || '|(?<![[:alnum:]])/(?=[[:alpha:]]{2})',     -- REPRESENTATIVE /SUPERVISOR
        ' ', 'g')
$$;

ALTER TABLE chunks ADD COLUMN search_vector tsvector
    GENERATED ALWAYS AS (to_tsvector('english', split_joined_words(chunk_search_text(section, text)))) STORED;
CREATE INDEX chunks_search_vector ON chunks USING gin (search_vector);

CREATE TABLE embedding_configs (
    id        bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    model     text NOT NULL,
    revision  text NOT NULL,
    text_form text NOT NULL,
    dimension int  NOT NULL CHECK (dimension > 0),
    UNIQUE (model, revision, text_form)
);

CREATE TABLE chunk_embeddings (
    chunk_id  bigint NOT NULL REFERENCES chunks (id) ON DELETE CASCADE,
    config_id bigint NOT NULL REFERENCES embedding_configs (id),
    embedding public.vector NOT NULL,
    truncated boolean NOT NULL,
    PRIMARY KEY (chunk_id, config_id)
);
```
- **The `public` schema is named on purpose.** Each integration test runs with a `search_path` that holds only its own schema. Without `WITH SCHEMA public`, the first test would install the extension inside its schema and delete it at the end. Queries therefore use `public.vector` and `OPERATOR(public.<=>)`. Adding `public` to the tests' `search_path` is not an option: `.env.example` points the tests at the same database as the real corpus.
- `split_joined_words` leaves single letters together ("A/C", "p.m.", "U.S.", "M/V"), because a loose letter matches unrelated chunks. It serves full-text search only. The embedded, reranked, stored and displayed texts do not change, so neither does the text form of the embeddings.
- The generated column rewrites `chunks` once and fills the full-text index for the stored corpus. `ingest` and `rechunk` keep working, because their `COPY` names its columns.
- There is no vector index (ADR-0005).
- `tests/unit/test_migrate.py` lists the migrations by name and is updated with this one.

## Contracts

### Package layout
| Path | Change |
|---|---|
| `src/offshore_rag/retrieval/models.py` | new: `EmbeddingModelSpec`, `RerankModelSpec`, the pinned `EMBEDDING_MODEL` and `RERANK_MODEL`, `TEXT_FORM`, protocols, `ModelError`, `load_embedder`, `load_reranker` |
| `src/offshore_rag/retrieval/local_models.py` | new: `sentence-transformers` implementations, `download_models` |
| `src/offshore_rag/retrieval/store.py` | new: `RetrievalStore`, all the SQL of this spec |
| `src/offshore_rag/retrieval/embed.py` | new: `run_embed`, `EmbedSummary` |
| `src/offshore_rag/retrieval/search.py` | new: `SearchRequest`, `run_search`, `fuse`, `SearchResponse`, `CoverageError` |
| `src/offshore_rag/retrieval/output.py` | new: text and JSON formats |
| `src/offshore_rag/ingestion/chunking.py` | `available_strategies()`, read from the registry |
| `src/offshore_rag/config.py` | `search_rerank: bool = True`, `search_candidates: int = 50` (at least 1) |
| `src/offshore_rag/cli.py` | `embed`, `search`, `models download` |
| `pyproject.toml` | optional group `models = ["sentence-transformers>=6.3,<7"]`; mypy skips that package, so local and CI type checks agree |
| `.env.example`, `README.md` | the two settings; installation and use of the new commands |

### Model interfaces
```python
@dataclass(frozen=True)
class Embedded:
    vector: Sequence[float]   # normalized
    truncated: bool           # the input was over the model's limit

class Embedder(Protocol):
    def embed_passages(self, texts: Sequence[str]) -> list[Embedded]: ...
    def embed_query(self, text: str) -> Embedded: ...      # adds the model's query instruction

@dataclass(frozen=True)
class RerankScore:
    score: float
    truncated: bool

class Reranker(Protocol):
    def score(self, query: str, passages: Sequence[str]) -> list[RerankScore]: ...

class ModelError(RuntimeError):   # model, stage ("embedding" | "reranking"), reason
    ...

def load_embedder(spec: EmbeddingModelSpec) -> Embedder: ...
def load_reranker(spec: RerankModelSpec) -> Reranker: ...
```
**Test seam.** `cli.py` reads `models.EMBEDDING_MODEL`, `models.RERANK_MODEL`, `models.load_embedder` and `models.load_reranker` as attributes of the module at call time. Tests replace them with the doubles of `tests/support/models.py`. There is no setting or branch in `src/` that selects a double (constitution §7).

### CLI and exit codes
| Command | Exit codes |
|---|---|
| `offshore-rag embed [--strategy NAME …]` | 0 complete, also when some chunks were over the input limit; 1 unknown strategy, no chunks, model failure (says how many chunks are left), database unreachable or not migrated |
| `offshore-rag search QUERY [--strategy NAME] [--limit N] [--json]` | 0 results; 3 results with partial embeddings; 1 every fatal case of AC-003-09 to AC-003-12 |
| `offshore-rag models download` | 0 both models are in the local cache; 1 download failure, naming the model |

Defaults: `--strategy fixed_words`, `--limit 10`. The limit is validated in the code and not by Typer, whose usage errors exit with 2.

### JSON output
```json
{
  "query": "…", "strategy": "fixed_words", "reranked": true,
  "notices": [{"code": "passages_not_answer", "message": "…"}],
  "results": [{
    "rank": 1, "source_url": "…", "doc_type": "panel_report", "page_start": 12, "page_end": 13,
    "chunk_id": 4711, "strategy": "fixed_words", "section": null, "text": "…", "found_by": ["lexical", "semantic"]
  }],
  "durations_ms": {"model_load": 0, "query_embedding": 0, "lexical": 0, "semantic": 0, "fusion": 0, "reranking": 0, "total": 0}
}
```
`reranking` is `null` when it is off. `model_load` is not one of the stages of AC-003-04; it is reported because in a one-shot command it can take longer than the search itself. Scores are left out: they are not comparable between queries and would read as confidence.

### Test doubles
`tests/support/models.py`, never imported from `src/`:
- **Embedder:** a fixed table of concept words → axes, so a test decides which texts are close without sharing words. Configurable input limit in words, call log, and failure after N batches.
- **Reranker:** prefers the passages that contain a given marker; can fail on load or on use.

Both raise `ModelError` as the real ones do. The conversion of library errors into `ModelError` is tested separately, with a stub `sentence_transformers` module placed in `sys.modules`.

## Test strategy
Acceptance tests live in `tests/retrieval/`, run the CLI in process and use Postgres and the doubles. The corpus is the committed fixtures plus small documents inserted by a helper.

| AC | Layer | Test |
|---|---|---|
| AC-003-01 | integration (Postgres) | fixtures in both strategies → `embed`: one row per chunk for the configuration; chunk rows identical before and after; summary counts, duration and the image-only document listed |
| AC-003-02 | integration (Postgres) | second `embed` makes no model call; replaced document and re-chunked set: only the new chunks are embedded, no orphan rows, the old text is not found; interruption after one batch, then resume; `ingest` and `rechunk` with loaders that fail if called |
| AC-003-03 | integration (Postgres) | double with a small limit: `truncated` stored, chunk listed with URL and ordinal, again on a second run; a word beyond the limit found by lexical search; long query gives `query_truncated` |
| AC-003-04 | integration (Postgres) | fields, order and count of the results in text and JSON; text equal to the stored one; default and named strategy; every duration present |
| AC-003-05 | integration (Postgres) | `SEARCH_RERANK=false`, `SEARCH_CANDIDATES=3` and more than 3 chunks, so that neither list holds the whole corpus: an identifier-only chunk and a paraphrase-only chunk both returned with their `found_by`; a chunk first in both lists is first |
| AC-003-06 | integration (Postgres) + unit | reranker double promotes a lower chunk; reranking off gives the fusion order and `rerank_off`; two runs are equal, with tied scores; unit tests of `fuse` |
| AC-003-07 | integration (Postgres) | term only in the label: found by lexical search and present in the text the embedder received; stored and displayed text without it; the three marker labels are not searchable |
| AC-003-08 | integration (Postgres) | a word that chunks hold only joined to another (`galley/diner`, `fell.The`) is found by lexical search, without the `no_lexical_match` notice; uncovered topic with no shared word: exit 0, `no_lexical_match`, all results semantic only, no text besides notices and results; `passages_not_answer` also on a normal search |
| AC-003-09 | CLI, no database | empty and blank query, limit 0 and -1, unknown strategy: exit 1 with a `DATABASE_URL` on a closed port that must not appear in the message, and loaders that fail if called |
| AC-003-10 | integration (Postgres) | one case per cause, with its message and fix; partial embeddings: results, counts, exit 3; `embed` for a strategy without chunks |
| AC-003-11 | integration (Postgres) + unit | each model failing on load and on use: exit 1, model and stage named, no results; missing model files: the message names `models download`; failure in the middle of a build keeps the stored rows and says how many are left; unit: library errors → `ModelError` |
| AC-003-12 | CLI + integration | closed port, and a schema missing or migrated only to 0002, for `embed` and `search`: exit 1, no password, loaders never called |

Tests without an AC id: notices for a query made only of stop words, `rerank_truncated`, non-finite vectors rejected, query absent from the logs, output redirected with a non-UTF-8 encoding, and `models download` with a stubbed downloader. One `llm`-marked test loads the two real models and checks dimension, limit and a trivial ranking; it runs only locally.

## Evaluation impact
None that can be measured: there is no golden set, so no retrieval metric exists before or after this change. Spec 004 creates it. This plan makes no quality claim.

Before the PR, `embed` and a few searches run with the real models on the local 690-document corpus, for both strategies. The PR description gets the build duration, the number of chunks over the limit and the time per stage on CPU, and on GPU if PyTorch with CUDA is installed. That run needs Docker, the `models` packages and about 225 MB of weights, and the user is asked before anything is downloaded. `eval-auditor` takes part in `/sdd-verify`, because the branch touches retrieval.

## Risks
- **Empty form fields in `structure_aware`.** Of 8,631 district chunks rebuilt from the local PDFs, 4,357 have 18 words or fewer, and the most frequent ones are a form heading with no content ("19. LIST THE CONTRIBUTING CAUSE(S) OF ACCIDENT:"). A question about contributing causes may fill the first results with them. The default strategy, `fixed_words`, does not have this problem. See *Open points for the spec*, P2.
- **Cut chunks.** 43 of 5,517 `fixed_words` chunks (0.8%) and 14 of 10,774 `structure_aware` chunks (0.1%) exceed 512 tokens, counted with the real model (ADR-0004). They are listed.
- **Latency on a CPU.** Reranking 50 chunks may take seconds. Every stage is timed, and `SEARCH_CANDIDATES` and `SEARCH_RERANK` reduce the work.
- **Lexical ranking without word rarity**, and any-word matching that rarely comes back empty (ADR-0005).
- **Words joined to a number.** Most stay joined ("H2S/15MIN", "1/2-inch", "area.1"), so their parts are not found on their own. Separating "H2S/15MIN" would match "H2S" with text printed on every form (ADR-0005).
- **Identifiers split by the Postgres parser.** "SS-209" may be read as "ss" and "-209". Whole identifiers in the same form still match, because query and chunk are parsed the same way; other spellings may not.
- **Doubles hide real model behaviour.** The `llm` test and the local run cover it; CI does not.
- **Table rewrite.** The migration locks `chunks` while it fills the new column. That is acceptable for a single-user database of this size.

## Open points for the spec
Found while planning and resolved in the spec (questions 9, 12 and 13):
- **P1. Marker labels.** `preamble`, `alert` and `structure_not_recognized` are not searchable (AC-003-07).
- **P2. Very short chunks** (spec question 9). Mostly empty form fields. They are searched like the rest and measured in spec 004.
- **P3. Model files.** `models download` fetches them; `embed` and `search` never do (AC-003-11, ADR-0004).

## ADRs
- **ADR-0004 (proposed):** `bge-small-en-v1.5` and `ms-marco-MiniLM-L6-v2` through `sentence-transformers`, as an optional install, with an explicit download command.
- **ADR-0005 (proposed):** exact vector search, any-word full-text search and reciprocal rank fusion, all in Postgres.
