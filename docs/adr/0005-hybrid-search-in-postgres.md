# ADR-0005: Hybrid search in Postgres: exact vectors, any-word full-text search, rank fusion

- **Status:** proposed
- **Date:** 2026-12-29
- **Originating spec:** 003
- **Decided by:** pending (Tiago Meilan, when approving the plan of spec 003)

## Context
ADR-0001 chose Postgres 16 with pgvector and built-in full-text search. Spec 003 needs three decisions that ADR-0001 left open: how vectors are searched, how a natural-language question becomes a full-text query, and how both rankings are combined. The local corpus has 16,291 chunks in two strategies, and one search reads one strategy (5,517 or 10,774 chunks).

## Options considered

### Vector search
- **A: exact search** (no vector index). pgvector's default, with perfect recall. Every search compares the query with every chunk of the strategy.
  - For: nothing to tune, no recall lost to the index, and results that repeat. A `vector` column without a fixed dimension is enough, so another model needs no migration.
  - Against: the cost grows linearly with the corpus.
- B: HNSW index. Fast on large tables, but approximate. It has build and query parameters, needs care when filtering by strategy, and needs a fixed dimension. It would also mix index error into the comparison of strategies in spec 004.

### Full-text query
Postgres joins the words of a plain query with AND (`plainto_tsquery`, `websearch_to_tsquery`). A question such as "What caused the crane boom to fail?" would then only match chunks that contain all of its words.
- A: AND. Precise for two or three keywords, usually empty for a question.
- **B: OR**, ranked by `ts_rank`. Any shared word is a match, and chunks that share more words rank higher.
- C: BM25 through an extension or a separate index. Better ranking, because it weighs rare words more, which Postgres ranking does not do. It needs another database image or a second store, which ADR-0001 rejected.

### Combining both rankings
- **A: reciprocal rank fusion (RRF)**, named in the roadmap. Each chunk scores the sum of 1/(60 + rank) over the lists it is in. It needs no comparable scores.
- B: a weighted sum of normalized scores. It needs weights, and there is no evaluation data to choose them.

## Decision
- **Exact vector search** by cosine distance.
- **Any-word (OR) full-text search** with the `english` configuration, ranked by `ts_rank` without length normalization, because dividing by length would favour the many very short `structure_aware` chunks.
- **RRF with the constant 60**, a common default, equal weights, and ties broken by chunk id.

## Consequences
- One database, no new service and no index parameters. The only new index is a GIN index for full text.
- Rare words such as a lease number count the same as common ones in the lexical ranking. Semantic search and reranking compensate in part; spec 004 shows whether that is enough. If not, option C is the next candidate.
- With OR, an uncovered topic can still share a common word with the corpus ("incident"). The "no words matched" notice of AC-003-08 therefore appears only when no word at all matches.
- `embed` and `search` name the `public` schema for the vector type and operator, because integration tests run in their own schema (plan 003, *Migration 0003*).
- Revisit the exact search if the semantic stage takes more than about 200 ms on the workstation, a figure chosen here as a trigger and not a measured limit. `search` reports that time.
