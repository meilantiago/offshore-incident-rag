---
id: "003"
title: Hybrid retrieval
status: approved
roadmap_refs: ["R2", "brief §3.2", "brief §1"]
approved_hash: sha256:4dfa22041375183bb6992bf507186f8f81a0677948c01e24b7281385d9c68171
approved_at: 2026-12-29
approved_by: Tiagod
---

# 003 — Hybrid retrieval

## Problem
A safety or operations engineer has questions about hundreds of BSEE reports with "no cross-document search" (brief §1). Specs 001 and 002 turned those reports into chunks with page ranges, but nothing can search them yet. The local sample holds 690 documents and 3,809 pages, cut into 5,517 `fixed_words` and 10,774 `structure_aware` chunks (structural report of 2026-11-07).

Neither kind of search is enough by itself. Lexical search finds exact terms such as a lease number or "Form 2010", but misses a passage that says the same thing in other words. Semantic search finds paraphrases, but can miss an exact identifier. Brief §3.2 asks for both, followed by **reranking**.

This spec delivers **hybrid retrieval** as a `search` command: a query goes in, ranked chunks come out, each with its document and pages. It is useful before R3 exists, because it takes an engineer to the page to read. It is also the tool a person needs to find passages while writing the **golden set**.

Spec 002 said that R2 would be delivered by "this spec and the next one". The rest of R2 does not fit in one spec: search alone takes 12 acceptance criteria, the limit of constitution §9. This spec therefore covers search only, and the evaluation and the two remaining chunkers go to specs 004 and 005 (question 1). Until the evaluation exists, **nothing in this spec supports a claim about retrieval quality**.

## Users
- **Safety / HSE engineer and operations engineer**: run `search` from the command line and open the cited pages.
- **System operator**: builds the embeddings, chooses the chunking strategy that is searched, and reads coverage and latency.
- **The system itself**: R3 will use the same retrieval to collect evidence, and the evaluation spec will measure it.

## Stories
- As a safety engineer, I want to search all reports with a question in my own words, so that I find relevant passages even when the report uses other terms.
- As an operations engineer, I want exact terms (a block, a piece of equipment, a form number) to be found, so that I can locate precedents for a specific operation.
- As an engineer, I want every result to show its document, pages and text, so that I can check the source myself.
- As a system operator, I want to add embeddings only for chunks that lack them, so that updating the corpus is cheap on a modest workstation.
- As a system operator, I want search to say when it is incomplete or cannot run, so that nobody takes a partial search for a full one.

## Definitions
- **Searched strategy**: the one chunking strategy whose chunks a search reads.
- **Embedding configuration**: the embedding model, its version, and which text of a chunk is embedded (with or without its section label). Two embeddings are comparable only when all three are equal.
- **Search result**: a chunk returned by `search`. It is not yet **evidence**, which the glossary reserves for chunks passed to the generator (R3).
- **Fusion**: combining the lexical and the semantic ranking into one.
- **Exit codes**: as in the existing commands, 0 is success, 1 is fatal, and 3 means the command finished but something is missing.

## Acceptance criteria
Criteria that rest on a resolved question name it.

- **AC-003-01** — Given a corpus with `fixed_words` and `structure_aware` chunks, when the operator builds the embeddings for both strategies, then every chunk of both has exactly one embedding for the current embedding configuration, and that configuration is recorded with it. Chunk ids, text and page ranges do not change. A summary is printed with, per strategy, the chunks embedded, the chunks that already had an embedding, the documents with no chunk (which search cannot find, for example image-only documents) and the duration.
- **AC-003-02** — Given a corpus with complete embeddings, when the operator builds the embeddings again, then none is computed and the number of stored embeddings does not change.
  - `ingest` and re-chunking build no embeddings and load no model: the build is a separate command (question 7).
  - After a document is replaced (AC-001-09) or a chunk set is rebuilt (AC-002-09), the next build embeds only the new chunks, no embedding of a deleted chunk remains, and `search` never returns the old text.
  - After a build that was interrupted, the next build computes only the missing embeddings.
- **AC-003-03** — Given a chunk longer than the embedding model's input limit, when the operator builds the embeddings, then the chunk is embedded from the part that fits, and the summary gives the number of such chunks per strategy and lists each one with its source URL and ordinal. A word beyond the limit is still found by lexical search. Given a query over the limit, `search` states that semantic search used only the beginning of the query (question 4).
- **AC-003-04** — Given a corpus with complete embeddings, when an engineer runs `search` with a query, then it exits with code 0 and prints at most the requested number of results (10 by default), best first.
  - Each result shows its rank, source URL, document type, page range, chunk id, chunking strategy, section label if it has one, its text exactly as stored, and whether lexical search, semantic search or both found it.
  - Every result comes from the searched strategy: `fixed_words` by default, or the one the engineer names (question 2).
  - A machine-readable output option gives the same results in the same order, with the duration of each stage (query embedding, lexical search, semantic search, fusion, reranking) and the total.
- **AC-003-05** — Given reranking switched off, a chunk that only lexical search can find (an exact identifier) and another that only semantic search can find (no word in common with the query), when an engineer runs a query that targets both, then both chunks are in the results, each marked with the search that found it. A chunk ranked first by both searches is the first result.
- **AC-003-06** — Given reranking switched on, which is the default, and a reranking model that prefers a chunk that fusion did not rank first, when an engineer runs `search`, then that chunk is the first result, the results follow the reranking model's order, and every result had been found by lexical or semantic search. With reranking switched off in configuration, the results follow the fusion order and the output says that reranking is off. In both cases, running the same query again on the same corpus gives the same results in the same order, including ties.
- **AC-003-07** — Given a `structure_aware` chunk whose section label contains a term that its text does not, when an engineer searches that strategy for the term, then lexical search finds the chunk, and the text given to the embedding model included the label. The text shown and the text stored do not include the label (question 3). The label values `preamble`, `alert` and `structure_not_recognized` are markers and not words of the report: they are not searchable and are not given to the embedding model (question 12).
- **AC-003-08** — Given a query about something the corpus does not cover, with no word in common with any chunk, when an engineer runs `search`, then the output states that no chunk contains the words of the query and that the results are only the nearest passages by meaning. It exits with code 0, marks every result as found by semantic search only, and prints no answer, summary or claim that the corpus supports one. Every `search` output, with or without lexical matches, states that results are passages to read and not an answer (question 8).
- **AC-003-09** — Given an empty or whitespace-only query, a requested number of results below 1, or an unknown chunking strategy, when an engineer runs `search`, then it exits with the fatal code before loading any model or reading the database, names the invalid input (and the available strategies when the strategy is unknown) and prints no results.
- **AC-003-10** — Given a searched strategy that cannot be searched in full, when an engineer runs `search`, then the outcome depends on what is missing:
  - with an empty corpus, no chunks for that strategy, no embeddings, or embeddings only from another embedding configuration, it exits with the fatal code, says which of these it is and which step fixes it, and prints no results. For another configuration it names the stored and the current one;
  - with embeddings for only some of its chunks, it prints the results, warns how many chunks and documents semantic search could not see, and exits with code 3 (question 6);
  - building embeddings for a strategy with no chunks exits with the fatal code and names the strategy.
- **AC-003-11** — Given an embedding or reranking model that cannot be loaded or fails while running, when an engineer runs `search`, then it exits with the fatal code, names the model and the stage that failed, and prints no results. It does not fall back to a partial search (question 5). Neither `search` nor the embedding build downloads a model: when its files are not on the machine, this same error names the command that downloads them (question 13). If the embedding model fails while embeddings are being built, the build exits with the fatal code, the embeddings already stored remain valid, and the message says how many chunks are left.
- **AC-003-12** — Given an unreachable database, or a schema that is missing or not fully migrated, when `search` or the embedding build runs, then it exits with the fatal code before loading any model and names the connection without the password, as `ingest` does (AC-001-12).

## Refusal and constitution §5
`search` returns passages, not answers, so it has nothing to refuse. The part of §5 that applies is traceability: every result carries its document, pages and chunk id, and no text is generated. Because semantic search always finds a nearest passage, a result does not mean that the corpus supports an answer. AC-003-08 makes the output say so. Deciding that the evidence is insufficient, and refusing, is R3.

## Non-goals
**Later R2 specs (question 1)**
- **Retrieval evaluation (spec 004)**: the first golden set, recall@k and MRR with bootstrap intervals, the paired comparison of `fixed_words` and `structure_aware`, and the first threshold. This includes the quality gates that spec 002 left to "the retrieval spec" (002, question 9). See *Handed to the evaluation spec*.
- **Sentence-based and semantic chunkers (spec 005)**: both chunkers and the comparison of the four strategies (002, question 7). They come after the evaluation, because without it there is no way to tell whether they help.

**Not in this spec**
- **Answering, grading evidence, rewriting queries and refusing**: R3.
- **A relevance cut-off**: there is no data yet to set one (question 8).
- **Changing the chunkers**, including the 250-word size cap and the very short chunks (questions 4 and 9).
- **Deleting a strategy or declaring a winner**: this needs the comparison in the evaluation spec.
- **Filters** by document type, date or operator, and Form 2010 page-1 metadata: not in the roadmap item.
- **Collapsing repeated content**: if BSEE publishes the same PDF at two URLs, both are documents and both can appear in the results.
- **Queries in languages other than English**: the corpus is in English and ADR-0001 plans an English embedding model (question 11).
- **Text in image-only pages**: it has no chunks. AC-003-01 reports the documents that cannot be found.
- **An HTTP API**: R5. **Query analytics**: listed under "Later" in the roadmap.
- **Parsing**: malformed PDFs keep the behaviour of AC-001-10.

## Data and provenance
**Read.** The documents, pages and chunks stored by specs 001 and 002. The source is BSEE, with the URLs and licence recorded in spec 001 (US federal works, 17 U.S.C. §105, with its caveat on third-party images). No new document is downloaded.

**Created.** Embeddings and search indexes in Postgres, derived from the chunks. An embedding lives as long as its chunk. All of it can be rebuilt from the stored chunks.

**Queries.** The query text is not stored in the database or written to the logs, because it can reveal what an operator is working on. Logs carry durations and counts.

**Models.** Local open models, used under their own licences, which the plan records. A separate command downloads their files at a pinned version (question 13). They run on the target workstation (4 GB of VRAM, 16 GB of RAM) and on a CPU. Chunk text and queries are not sent to an external service.

**Tests.** CI does not download models, use a GPU or contact bsee.gov. Acceptance tests use the committed BSEE fixtures, generated PDFs, and deterministic model doubles that live only in `tests/` (constitution §7). They verify behaviour, not the quality of real models. Before the PR, the build and a few searches are run with the real models on the local sample, and the durations and counts go in the PR description.

**Never committed.** Embeddings, model files and the downloaded corpus.

## Metrics
- **Search latency per stage and in total** (AC-003-04), to learn what reranking costs on the workstation. No target is set: no measurement exists yet.
- **Embedding build**: chunks embedded, duration per strategy and chunks over the input limit, to size a full rebuild and check whether the 250-word cap suits the model.
- **Coverage**: chunks without embeddings and documents without chunks, so that the blind spots of search are visible.
- **Retrieval quality**: not measured here, and no recall target is given because no number exists. It starts with the evaluation spec.

## Handed to the evaluation spec
These points do not change the acceptance criteria above and do not block this spec. They are recorded now because a person has to write the golden set, and that can start as soon as `search` works.

- **How relevance is recorded.** The glossary defines the golden set by "relevant chunks", but chunk ids and boundaries change with every strategy and every rebuild. Proposal: record the source URL, the content hash, the page and the quoted passage. A chunk of any strategy is then relevant when it contains the passage. The evaluation spec defines how to count a passage split between chunks. If a strategy left the passage out, that counts as a miss.
- **Who writes the questions.** Proposal: agents propose items in `eval/candidates/` from a random sample of documents of each type, and a person edits, accepts or rejects each one. Passages must come from reading the pages and not only from `search` results, or the set would favour the current system.
- **How many.** Proposal: about 50 to start. For a yes/no measure per question, the 95% interval is then at worst about ±14 points, against ±18 with 30 and ±10 with 100.
- **No golden set.** Proposal: the evaluation exits with the fatal code, says that the golden set is missing, writes no report, and never uses unreviewed candidates in its place. CI tests the metric calculations on a small set in `tests/`.
- **First threshold.** Proposal: the first run only reports. A person then sets the threshold in `eval/thresholds.toml` from the lower bound of the measured interval, and it does not go down afterwards (constitution §6).
- **Fair comparison.** The strategies have very different chunk sizes: the median district chunk is 250 words in `fixed_words` and 18 in `structure_aware`. The same k therefore gives very different amounts of text. Proposal: also compare them at an equal number of words.

## Inputs for the plan
Technical choices left out of the criteria. The first two probably need an ADR.
- The embedding and reranking models: licence, input limit, memory, speed on a CPU, pinned version, and how the files reach the machine.
- The storage and index of embeddings (exact or approximate search), and the lexical search configuration.
- The fusion parameters and how many chunks go to reranking.
- How CI avoids installing heavy model dependencies.

## Open questions
- [x] **1. Split the rest of R2** → three specs: 003 for search; 004 for the golden set, the evaluation, the first threshold and the comparison of the two existing strategies; 005 for the sentence-based and semantic chunkers and the comparison of all four. This replaces the single further spec that 002 announced.
- [x] **2. Default searched strategy** → `fixed_words`, the control and the only strategy that runs with the default configuration. `structure_aware` can be chosen per search (AC-003-04). No measurement favours either strategy yet.
- [x] **3. Section label** (left open by 002, question 4) → searchable in both lexical and semantic search; the stored and displayed text does not change (AC-003-07). Its effect can be measured in spec 004.
- [x] **4. Chunks over the embedding model's input limit** (002, question 3) → the 250-word cap stays. The plan chooses a model that fits it; a chunk still over the limit is embedded from the part that fits and listed in the summary (AC-003-03).
- [x] **5. Model unavailable** → `search` stops with an error and gives no results. There is no partial fallback (AC-003-11).
- [x] **6. Only some chunks have embeddings** → results, a warning saying how much is missing, and exit code 3 (AC-003-10).
- [x] **7. When embeddings are built** → in a separate command that the operator runs after `ingest` or re-chunking. Those two commands need no model (AC-003-02).
- [x] **8. Weak results** → shown, with the notice of AC-003-08. A cut-off is set only when evaluation data exists.
- [x] **9. Very short `structure_aware` chunks** → kept and searched like any other chunk. Spec 004 shows whether they hurt. Confirmed after reading their text while planning: they are mostly empty form fields, a heading with nothing after it. In district chunks rebuilt from the local PDFs, 4,357 of 8,631 have 18 words or fewer. The default strategy does not have this problem.
- [x] **10. Glossary and roadmap** → applied with this draft: *Embedding*, *Embedding configuration*, *Search result*, *Searched strategy* and *Fusion* in `docs/glossary.md`, and the split of R2 in `docs/product/roadmap.md`. The amended *Golden set* waits for spec 004: frozen, human-curated questions with their relevant passages (document, page and quoted text) and reference answers, in `eval/golden/`.
- [x] **11. Query language** → English only, as in ADR-0001. Spanish queries would need multilingual models and a change to that ADR.
- [x] **12. Marker labels** (plan P1) → `preamble`, `alert` and `structure_not_recognized` are not searchable. Real field and section titles are, `acronyms` included (AC-003-07).
- [x] **13. How the model files reach the machine** (plan P3) → an explicit download command with pinned versions. `search` and the embedding build never download anything (AC-003-11).
