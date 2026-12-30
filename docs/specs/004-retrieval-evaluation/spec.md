---
id: "004"
title: Retrieval evaluation
status: approved
roadmap_refs: ["R2", "brief §3.2", "brief §3.4"]
approved_hash: sha256:627a7dc6c9244a823abad8fd45e72c3620a9266a255a29498dbf870d752c7664
approved_at: 2026-12-30
approved_by: Tiagod
---

# 004 — Retrieval evaluation

## Problem
Spec 003 delivered `search`, and nobody knows how good it is. Its README section says so: "How good the results are has not been measured yet". Brief §3.4 asks the product to measure itself on a frozen evaluation set, brief §4 asks for quality claims that come from evaluation reports, and constitution §6 fixes the rules: a **golden set** curated by a person, a bootstrap interval on every metric, and a paired test for every comparison.

Several decisions are waiting for these numbers:
- `fixed_words` is the default **searched strategy** only because it is the control (003, question 2). Whether `structure_aware` retrieves better is unknown.
- ADR-0005 accepted a lexical ranking that does not weigh rare words, and left it to this spec to show whether that is enough.
- ADR-0004 accepted that some chunks are embedded only in part, and 003 (question 9) kept the very short `structure_aware` chunks. Both may cause misses.
- Spec 005 will add two more strategies, which cannot be judged without a way to measure them.

This spec delivers the format and the checks of the golden set, the **retrieval evaluation** command, and the first comparison of the two existing strategies. No retrieval figure exists today, so this spec states no expected value and no quality target.

## Users
- **System operator**: runs the evaluation on the local corpus, reads the report and sets the first threshold.
- **Curator** (a person, today the repository owner): reviews the **candidates**, corrects or rejects them, and moves the accepted ones to `eval/golden/`. No agent can do this step (constitution §6).
- **The system itself**: spec 005 and R4 reuse the golden set, the metrics and the paired comparison.
- Safety and operations engineers do nothing here. They benefit from a default strategy chosen with evidence.

## Stories
- As a curator, I want each candidate checked against the stored documents before I accept it, so that I spend my time on the question and not on finding typing errors.
- As a system operator, I want recall and MRR with their uncertainty, so that I do not read a small difference as an improvement.
- As a system operator, I want both strategies compared on the same questions and with the same amount of text, so that the larger chunks do not win only because they are larger.
- As a system operator, I want to see at which stage a passage was lost, so that I know what to improve next.
- As a system operator, I want the evaluation to stop when it cannot measure properly, so that no wrong number reaches a report.

## Definitions
- **Passage**: a contiguous quote from one page of a document, recorded with the source URL, the content hash, the page and the text. It has at most 40 words. `fixed_words` windows overlap by 40 words, so a passage of that size is always whole in one of them. Longer evidence is recorded as several passages.
- **Golden item**: an id, a question, its passages or the mark that the corpus does not support it, an optional reference answer, and who reviewed it and when.
- **Found at rank k**: the first k results together contain the whole passage, on that page of that document (AC-004-05, question 4).
- **recall@k**: for one question, the share of its passages found at rank k or before. The metric is the mean over the questions.
- **MRR@10**: for one question, 1 divided by the rank at which its first passage is found, or 0 if none is found in the first 10. The metric is the mean over the questions.
- **Recall at equal text**: like recall@k, but the results are read in order while their total stays within 2,500 words, which is what ten full `fixed_words` chunks hold (question 5).
- **Exit codes**: as in the existing commands, 0 is success, 1 is fatal, and 3 means the command finished but something is missing.

## Acceptance criteria
Criteria that rest on a resolved question name it.

- **AC-004-01** — Given a file of candidates, or the golden set, whose items are well formed and whose passages are all in the stored corpus, when a person runs the golden set check on it, then it exits with code 0 and prints the number of items per document type, of passages and of questions without support. A passage matches when its words are on the stated page of the stored document with that content hash, ignoring only differences in white space. The check runs no search, loads no model and writes nothing.
- **AC-004-02** — Given a golden set that is missing, empty or malformed, when the evaluation or the check runs, then it exits with the fatal code before loading any model or reading the database, names every problem with its item id, and writes no report.
  - Malformed means: an item without an id or a question; a repeated id or question; a passage without its source URL, content hash, page or text, or with more than 40 words; no passages and no mark that the corpus does not support the question, or both at once; a golden item that does not say who reviewed it and when. Candidates do not need the last field.
  - The evaluation reads only `eval/golden/`. When it is missing and candidates exist, the message says that a person has to review them, and they are not used.
  - A malformed golden set committed to the repository makes the tests fail in CI, without a corpus. With no golden set committed, that test passes.
- **AC-004-03** — Given a golden set in which some items no longer match the corpus (the document is not stored, its content hash is different, or the passage is not on that page), when the evaluation runs, then it measures every strategy on the remaining items, lists each item left out with its id, source URL and cause, marks the report as incomplete, and exits with code 3 (question 6). If no item with passages matches, it exits with the fatal code and writes no report. The check lists the same items and also exits with code 3.
- **AC-004-04** — Given a valid golden set and a corpus with complete embeddings for `fixed_words` and `structure_aware`, when the operator runs the evaluation, then it exits with code 0, writes a machine-readable report and prints a summary.
  - Both carry, per strategy, recall@5, recall@10, MRR@10 and recall at equal text, each with its 95% bootstrap interval, resampled by question, and the number of questions. recall@10 is also given per document type, with the number of questions of each.
  - On a small test set the metrics equal the values worked out by hand, including a question with several passages, one with none found and one whose passage is found at rank 10.
  - The results measured are the ones `search` returns for the same question, strategy and settings.
  - The report states that questions asking for every incident of a kind are not measured (question 3).
  - When every question has the same score, the report says that the width of the interval, which is zero, does not mean certainty.
- **AC-004-05** — Given golden passages that the strategies cut in different ways, when the evaluation decides whether a passage was found, then:
  - a passage that is whole in one chunk is found at the rank of the first such chunk;
  - a passage split between chunks is found at the rank where the results first contain all of its parts, and not before (question 4);
  - a passage that is in no chunk of a strategy, because the strategy removed that text, counts as not found and the question stays in the metric;
  - the same words in a different document do not count, but the same file (equal content hash) published at another URL does.
- **AC-004-06** — Given an evaluation of both strategies, when the report compares them, then it gives the difference in recall at equal text (question 5) with its 95% interval and the p-value of a paired test on the same questions, and the number of questions where each strategy did better. The same figures for recall@10 are given and marked as secondary.
  - The difference is called significant only when the p-value is below the level stated in `eval/thresholds.toml`. Otherwise the report says that the evaluation did not show a difference, and never that the strategies are equal.
  - The report gives the median number of words in the first ten results of each strategy, and how many questions ran out of results before reaching 2,500 words.
  - With a test set built so that one strategy is clearly better, the difference is significant and has the right sign. With two identical rankings, it is zero and not significant.
  - The evaluation does not change the default searched strategy.
- **AC-004-07** — Given an evaluation run, when the operator reads the report, then it shows where passages were lost, per strategy:
  - recall@10 of the lexical ranking alone, of the semantic ranking alone, after **fusion** and after **reranking**, each with its interval. With reranking switched off, the report says so and leaves that stage out;
  - every passage not found in the first ten results, with one cause: in no chunk, not among the candidates of either search, or among the candidates but ranked lower. It also says whether the chunk that holds it was embedded only in part;
  - the share of the first ten results with 18 words or fewer, the size at which 003 (question 9) found mostly empty form fields.
- **AC-004-08** — Given golden items marked as not supported by the corpus, when the evaluation runs, then they are left out of every recall and MRR figure, and the report gives their number and states that retrieval alone cannot show whether the system refuses them. They never count as found or as missed. A golden set with only such items has nothing to measure: the evaluation exits with the fatal code, says so and writes no report (question 7).
- **AC-004-09** — Given a system that cannot be measured in full, when the operator runs the evaluation, then it exits with the fatal code, names the cause and the step that fixes it, writes no report and leaves earlier reports untouched. The causes are:
  - an unreachable database, or a schema that is missing or not fully migrated, named without the password (as in AC-003-12);
  - an empty corpus, or a strategy with no chunks, no embeddings, embeddings of another configuration, or **embeddings for only some of its chunks**. In the last case `search` gives results with a warning (AC-003-10), but a metric over a partial search would be wrong;
  - an embedding or reranking model that cannot be loaded or fails while running, on any question (as in AC-003-11);
  - a file `eval/thresholds.toml` that is missing or malformed, or has no significance level;
  - a corpus manifest that is missing or malformed, because the report has to say which of its documents are not stored (AC-004-10);
  - a chunk of a golden document whose text is not in the stored pages, because passages could not be located in that chunk set.
- **AC-004-10** — Given the same golden set, corpus and settings, when the evaluation runs twice, then every metric, interval and p-value is the same in both reports. Each report identifies what it measured: the content hash of the golden set, the number of documents and a fingerprint of the corpus, the documents of the manifest that are not stored (question 9), the parameters of each strategy, the embedding configuration, the reranking model, the search settings, the code version, the random seed and the number of resamples. It also has the date, the duration and the time per search stage. It names the golden items by id and does not repeat their questions, and neither do the logs.
- **AC-004-11** — Given a quality threshold for recall@10 in `eval/thresholds.toml`, when the evaluation runs, then the report shows the threshold, the measured value with its interval, and whether the value reaches it. With no quality threshold set, it says that none is set. The result does not change the exit code: turning it into a gate is R4 (question 8). An incomplete report (AC-004-03) says that it cannot be used to set or check a threshold.
- **AC-004-12** — Given a manifest and a corpus ingested from it, when the operator runs the command that records the hashes, then every entry without a hash whose document is stored gets the content hash of that document, and nothing else in the file changes. A second run leaves the file byte-identical.
  - Entries whose document is not stored, and entries that already have a different hash, are left as they are and listed, and the command exits with code 3. With none of those it exits with code 0.
  - With a missing or malformed manifest, or a database that is unreachable or not migrated, it exits with the fatal code and does not touch the file.

## Refusal and constitution §5
The evaluation answers no question, so it has nothing to refuse. Semantic search always returns a nearest passage, so for a question without support every result is wrong by definition, and recall has no meaning. Whether the system then refuses can only be measured when something decides to refuse (R3), and that metric is R4. AC-004-08 keeps such questions out of the retrieval figures and visible in the report.

## Human work and when it happens
CI can check the evaluation code without a golden set, so **green gates do not show that the golden set exists**. The steps below are done by a person, and the order matters (question 1).

| Step | Who | When |
|---|---|---|
| Approve the spec and the plan | the user | before any file is added under `eval/`: the `approval` gate rejects it earlier |
| Complete the local corpus with the missing Safety Alerts, embed it, and commit the manifest with its hashes (question 9) | an agent or the user, on the workstation | before the candidates are drafted |
| Draft the candidates from a random sample of documents | an agent, on the machine with the corpus | during the build |
| Review each candidate against the PDF page, and move the accepted ones to `eval/golden/` | the user | before the first evaluation, and before the merge |
| Run the evaluation with the real models | an agent or the user, on the workstation | after the golden set is committed |
| Set the first quality threshold | the user | after reading the first report, before the merge |
| Merge | the user | last |

The golden set is committed **before** the first run, so that nobody adjusts the questions after seeing the results. A later change to the set gives it another content hash, and figures from two versions of the set are not compared.

## Boundary with R4 and spec 005
| | This spec | Later |
|---|---|---|
| Metrics | retrieval: recall and MRR | R4: faithfulness, citation precision, correct refusals |
| Comparison | two strategies, within one run | 005: four strategies. R4: any configuration against the stored **baseline** |
| Threshold | recorded, and shown as reached or not | R4: `eval-regression` gate in CI |
| Reports | the first one is committed as evidence | R4: baseline storage and versioned reports as a routine |

## Non-goals
- **`eval-regression` gate, stored baseline and answer-level metrics**: R4. CI has no corpus or models, and how the gate runs there is for R4 to decide.
- **Sentence-based and semantic chunkers, and the comparison of four strategies**: spec 005.
- **Changing the search**: tuning the fusion, the number of candidates or the models, replacing the lexical ranking with BM25, or adding a relevance cut-off (003, question 8). This spec gives the evidence. Each change needs its own spec or ADR.
- **Changing the default strategy.** The report informs the decision, which the user takes afterwards.
- **Measuring the effect of the section label** (003, question 3): it needs a second set of embeddings without the label.
- **Writing or accepting golden items automatically.** Agents only propose candidates.
- **Questions that ask for every incident of a kind** (question 3).
- **An evaluation over HTTP or a dashboard**: not in the roadmap.
- **Parsing**: malformed PDFs keep the behaviour of AC-001-10. A document that failed to be ingested appears here as an item that does not match the corpus (AC-004-03).

## Data and provenance
**Read.** The documents, pages, chunks and embeddings stored by specs 001 to 003. The source is BSEE, with the URLs and licence recorded in spec 001 (US federal works, 17 U.S.C. §105). The evaluation downloads nothing.

**Corpus measured** (question 9). Everything on the listing pages, the scope set by spec 001. The local sample of 690 documents already has the panel and district reports of the listing that could be downloaded, but only some of the Safety Alerts. The rest are fetched with the existing `build-manifest` and `ingest` commands before the candidates are drafted. Documents that BSEE lists but does not serve stay in the manifest, and the report counts them as not stored.

**Committed.**
- `corpus/manifest.jsonl`: the manifest of the corpus measured, with the content hash of every document stored, so that others can rebuild it and notice a PDF that BSEE replaced.
- `eval/candidates/`: items proposed by agents, with the list of sampled documents and how they were drawn.
- `eval/golden/`: items accepted by a person. Passages are short quotes from public BSEE documents, each with its source URL and content hash. They do not include names, telephone numbers or e-mail addresses of people.
- `eval/thresholds.toml`: the significance level, 0.05 to match the 95% intervals, and later the quality threshold.
- `eval/reports/`: the report that supports a quality claim. The evaluation writes every report under `data/reports/`, as the other commands do, and the one to keep is copied here.

**Rules for the questions.** The first set has about 50 questions with passages: 20 from district reports, 15 from panel reports and 15 from Safety Alerts (question 2). Each is a question whose passages a person can list completely (question 3). They are written from the pages of a random sample of documents and not from `search` results, which would favour the current system. They use the words an engineer would use and do not copy the passage, which would favour lexical search. Golden questions never appear in prompts, examples, code or tests (constitution §6).

**Tests.** CI uses the committed fixtures, invented questions about them, and the model doubles in `tests/`. It downloads no model and does not contact bsee.gov.

**Never committed.** The corpus, the embeddings, the model files and the reports of trial runs.

## Metrics
- **recall@5, recall@10 and MRR@10 per strategy**: whether an engineer who reads the first results finds the passage. `search` shows ten results by default.
- **Recall at equal text**: the fair comparison between strategies. In district reports the median chunk has 250 words in `fixed_words` and 18 in `structure_aware`, so ten results are very different amounts of text.
- **Recall by stage and cause of each miss**: evidence for the decisions that ADR-0004 and ADR-0005 left open.
- **Duration, in total and per search stage**: what an evaluation costs on the workstation, which R4 needs to know.
- **No target is set.** The first threshold comes from the first measurement (question 8).

**What the first set can show.** With 50 questions, the 95% interval of a yes/no measure is at worst about ±14 points. For such a measure, a two-sided sign test only goes below 0.05 if at least six questions change, all in the same direction. Smaller differences will read as "not shown".

## Inputs for the plan
- `build-manifest` leaves the hash of each entry empty. AC-004-12 adds the command that fills them.
- The paired test, the number of resamples and the format of the golden set files.
- `search` takes as many candidates as the larger of `SEARCH_CANDIDATES` and the requested limit. Asking for more results than candidates therefore changes the ranking itself. The evaluation has to read its results without measuring a different search.
- Models should be loaded once per run and not once per question.

## Proposed glossary and roadmap changes
Not applied with this draft.
- **Golden set** (amended, as 003 question 10 announced): Frozen, human-curated questions with their relevant passages (document, page and quoted text) and, where written, reference answers, in `eval/golden/`.
- **Passage** (new): A contiguous quote of at most 40 words from one page of a document, with its source URL, content hash and page. It says what is relevant without depending on a chunking strategy.
- **Retrieval evaluation** (new): One run that measures the retrieval of one or more strategies on the golden set and writes a report.
- **Recall at equal text** (new): The share of a question's passages found when the results are read in order up to a fixed number of words.
- `docs/workflow.md` says that "the evaluation spec adds `eval-regression`". It should say R4, as the roadmap does.

## Open questions
- [x] **1. When is the golden set written?** → before the merge. The PR includes the golden set, the first report and the comparison, which is what the roadmap assigns to 004.
- [x] **2. How many questions, and from which documents?** → about 50 with passages: 20 from district reports, 15 from panel reports and 15 from Safety Alerts, so that each type has enough to be looked at. In proportion to the documents, panel reports would get only two or three.
- [x] **3. Which kind of question goes in the first set?** → only questions whose passages a person can list completely, usually from one document. Questions such as "which incidents involved…" (brief §1) are not measured yet, and the report says so (AC-004-04).
- [x] **4. How does a passage split between two chunks count?** → as found when the results include all of its parts. It matches what the generator will receive in R3 (AC-004-05).
- [x] **5. Which measure decides the comparison of strategies?** → recall at equal text, 2,500 words. It is fixed beforehand, so that nobody picks the favourable one later. recall@10 is reported as secondary, because it favours the larger chunks (AC-004-06).
- [x] **6. What happens when a golden item no longer matches the corpus**, for example because BSEE replaced the PDF? → it is left out and listed, the report is marked incomplete, and the exit code is 3 (AC-004-03). Not asked to the user: it follows the rule already accepted in AC-002-13 and AC-003-10, and is confirmed or changed at approval.
- [x] **7. Are questions without support, and reference answers, written now?** → no. The format accepts them, and they are written for R4, which measures them (AC-004-08).
- [x] **8. What does the first quality threshold do?** → after the first run, the user sets it at the lower bound of the interval of recall@10 for `fixed_words`, the default strategy. The evaluation reports whether it is reached, and R4 turns it into a gate (AC-004-11).
- [x] **9. Which corpus is measured?** → the full current listing, the scope of spec 001 (about 1,300 PDFs by its estimate), with its manifest and hashes committed. Figures from the local sample would have to be measured again once the missing Safety Alerts were added.
