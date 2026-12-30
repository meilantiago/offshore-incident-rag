# ADR-0006: Retrieval evaluation: quoted passages, bootstrap by question, exact sign-flip test

- **Status:** accepted (2026-12-30, with spec 004)
- **Date:** 2026-12-29
- **Originating spec:** 004
- **Decided by:** Tiago Meilan

## Context
Constitution §6 asks for a frozen golden set, a bootstrap confidence interval on every metric and a paired test for every comparison. It does not say how relevance is recorded, which interval, or which test. Specs 004 and 005 and roadmap item R4 will use the same answers, and changing them later makes old figures impossible to compare.

Three facts limit the choice:
- Chunk ids and boundaries change with every strategy and every rebuild, and the two strategies cut very differently (median 250 and 35 words in the local corpus of 690 documents).
- The first set has about 50 questions, most of them with one or two passages. Recall per question then takes few values, and most differences between two strategies are zero.
- The project has no numerical dependency of its own: `numpy` only arrives with the optional `models` group, which CI does not install.

## Options considered

### How relevance is recorded
- A: relevant chunk ids. Simple to score, but tied to one strategy and one build of the database.
- B: relevant pages. Survives any chunking, but a page can hold 500 words, and a chunk that shares only its header with the evidence would count.
- **C: quoted passages** of at most 40 words, with document, content hash and page, matched with chunks by word position.
  - For: independent of the strategy, checkable against the stored pages, and short to review. 40 words is the overlap of `fixed_words`, so such a passage is always whole in one of its chunks.
  - Against: more code than comparing ids, and a replaced PDF invalidates the item (the hash shows it).

### Interval
- **A: percentile bootstrap**, resampling questions. Simple to explain, and enough for a mean.
- B: BCa bootstrap. Better coverage for skewed statistics, but it is not defined when all the scores are equal, which can happen here.
- C: a formula for proportions (Wilson). Does not apply to recall with several passages or to MRR, and the constitution asks for a bootstrap.

### Paired test
- **A: exact sign-flip (randomization) test** on the differences per question. If the strategies were interchangeable, each difference could as well have the opposite sign. Recall per question is a fraction, so the full distribution can be computed with integers.
  - For: no assumption of normality, no random part, uses the size of the differences, and tests the same mean that is reported.
  - Against: about 30 lines of our own, which need their own tests.
- B: paired t-test. Needs a library, and approximates poorly with few non-zero differences.
- C: Wilcoxon signed-rank test. Tests ranks and not the mean, and needs a rule for the many zeros and ties.
- D: McNemar or sign test. Only for yes/no results; it ignores how large each difference is.

## Decision
- Relevance is a **quoted passage** of at most 40 words, matched by word position. A passage is found when the first k results together contain all of it.
- Intervals are **percentile bootstrap at 95%**, 10,000 resamples of the questions, with a fixed seed.
- Comparisons use the **exact two-sided sign-flip test** on the differences per question, at the level in `eval/thresholds.toml` (0.05).
- One measure decides each comparison and is named in the spec beforehand. The others are secondary.
- Everything uses the standard library.

## Consequences
- The golden set can be used with any chunking strategy, including the two of spec 005.
- With yes/no scores, at least six questions have to change in the same direction for significance (p = 0.031). A comparison on 50 questions only shows large differences.
- An interval and a test can disagree near the limit, because they are different methods. The test decides, and the interval shows the size.
- When all the scores are equal the interval has zero width. The report says that this is not certainty.
- Comparing four strategies in spec 005 means several tests at once. That spec has to decide on a correction.
- `eval-auditor` checks this method when a branch touches retrieval, prompts, models or `eval/`.
- Revisit it if the set grows to several hundred questions, or if questions about every incident of a kind are added. Those need another definition of relevance.
