# ADR-0005: Hybrid search in Postgres: exact vectors, any-word full-text search, rank fusion

- **Status:** accepted (2026-12-29, with spec 003)
- **Date:** 2026-12-29
- **Originating spec:** 003
- **Decided by:** Tiago Meilan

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
- **B: OR**, ranked by `ts_rank`. Any shared word is a match. Sharing more words and repeating them both raise the rank.
- C: BM25 through an extension or a separate index. Better ranking, because it weighs rare words more, which Postgres ranking does not do. It needs another database image or a second store, which ADR-0001 rejected.

### Words joined by a slash or a period
*Added on 2026-12-29, during the verification of spec 003.* The Postgres parser reads "galley/diner" as a file path and "fell.The" as a host name, and indexes each as one word.
- A: leave it. The notice of AC-003-08 is then false for the words that appear only like that.
- B: separate every pair of letters joined by "/" or ".". It breaks abbreviations: "A/C" becomes a search for the letter "c".
- **C: like B, but two single letters stay together** ("A/C", "p.m.", "U.S."). It also separates a list number from its word ("3.Rosebud") and a slash that follows a space ("REPRESENTATIVE /SUPERVISOR").
- D: like B, and also letters from digits ("H2S/15MIN"). "H2S" goes from 59 to 600 chunks because of text printed on every form, and half of its 50 lexical candidates change.

Measured on the 5,517 `fixed_words` chunks of the local corpus. A missed word is a whole word of four or more letters in a chunk that a search for it does not find there.

| | A | B | C |
|---|---|---|---|
| Missed words, counted once per chunk | 5,646 | 122 | 45 |
| Words never found in any chunk | 62 | 5 | 2 |
| Chunks found for "supervisor" (1,700 contain it) | 1,138 | 1,690 | 1,700 |
| Chunks found for "A/C" (2 contain it) | 2 | 516 | 2 |

What C still misses is mostly words joined to a number ("1/2-inch", "area.1") and pieces of URLs. "and/or" is now two very common words, so it is not searched. A unit with one single letter is still separated: "MCF/D" also matches chunks with a loose "d".

### Combining both rankings
- **A: reciprocal rank fusion (RRF)**, named in the roadmap. Each chunk scores the sum of 1/(60 + rank) over the lists it is in. It needs no comparable scores.
- B: a weighted sum of normalized scores. It needs weights, and there is no evaluation data to choose them.

## Decision
- **Exact vector search** by cosine distance.
- **Any-word (OR) full-text search** with the `english` configuration, ranked by `ts_rank` without length normalization, because dividing by length would favour the many very short `structure_aware` chunks.
- **Words joined by "/" or "." are separated, and abbreviations of single letters are not** (option C), for full-text search only, in the index and in the query.
- **RRF with the constant 60**, a common default, equal weights, and ties broken by chunk id.

## Consequences
- One database, no new service and no index parameters. The only new index is a GIN index for full text.
- Rare words such as a lease number count the same as common ones in the lexical ranking. Semantic search and reranking compensate in part; spec 004 shows whether that is enough. If not, BM25 is the next candidate.
- With OR, an uncovered topic can still share a common word with the corpus ("incident"). The "no words matched" notice of AC-003-08 therefore appears only when no word at all matches.
- `embed` and `search` name the `public` schema for the vector type and operator, because integration tests run in their own schema (plan 003, *Migration 0003*).
- Revisit the exact search if the semantic stage takes more than about 200 ms on the workstation, a figure chosen here as a trigger and not a measured limit. `search` reports that time.
