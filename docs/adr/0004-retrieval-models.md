# ADR-0004: Local models for retrieval and how they are installed

- **Status:** accepted (2026-12-29, with spec 003)
- **Date:** 2026-12-29
- **Originating spec:** 003
- **Decided by:** Tiago Meilan

## Context
Spec 003 needs an embedding model and a reranking model. ADR-0001 already chose local open models through `sentence-transformers`: "a small English embedding model and a cross-encoder". This ADR pins which ones, and how their code and files reach a machine.

Constraints:
- GTX 1650 with 4 GB of VRAM, 16 GB of RAM, and it must also run on a CPU. CI has no GPU and downloads no model (spec 003).
- MIT repository: model licences must allow this use.
- Chunks hold up to 250 words. Measured on the 690 local PDFs (2026-12-29) without a model tokenizer: each `fixed_words` chunk was given a lower bound (words and punctuation marks) and a pessimistic estimate (long words and numbers split further).

| 5,517 `fixed_words` chunks | Median | p90 | p99 | Over 510 tokens |
|---|---|---|---|---|
| Lower bound | 295 | 375 | 444 | 49 (0.9%) |
| Pessimistic estimate | 385 | 495 | 556 | 357 (6.5%) |

Counted later with the tokenizer of the model, after the decision (2026-12-29): median 325, and 43 chunks (0.8%) over the 512-token limit. The first row was not a true lower bound, because the tokenizer drops the control characters of garbled text. For `structure_aware`, 14 of 10,774 (0.1%).

A few chunks are extreme (over 6,000 punctuation marks, probably dotted lines). Fewer than 0.1% of the `structure_aware` district chunks go over 510 even in the pessimistic estimate.

## Options considered

Figures come from each model card, read on 2026-12-29. "—" means the card does not state it.

### Embedding model
| Model | Licence | Dim. | Input limit | Parameters | MTEB retrieval | Notes |
|---|---|---|---|---|---|---|
| **A: `BAAI/bge-small-en-v1.5`** | MIT | 384 | 512 | 33.4M (133 MB) | 51.68 | Optional instruction on queries, none on passages |
| B: `Snowflake/snowflake-arctic-embed-s` | Apache-2.0 | 384 | 512 (from its examples) | 33M | 51.98 | Trained partly on proprietary web search data |
| C: `sentence-transformers/all-MiniLM-L6-v2` | Apache-2.0 | 384 | 256 | 22.7M | 41.95 (from the card of B) | The median chunk does not fit |
| D: `nomic-ai/nomic-embed-text-v1.5` | Apache-2.0 | 768 | 8,192 | ~0.1B | — | No chunk would be cut; about three times the parameters and twice the vector size |

- C is out: its limit is below the lower bound of the median chunk.
- A and B are equivalent on paper (0.3 points on a general benchmark says nothing about BSEE reports).
- D removes the input limit problem at a higher cost per chunk on a CPU.

### Reranking model
| Model | Licence | Parameters | Published result |
|---|---|---|---|
| **A: `cross-encoder/ms-marco-MiniLM-L6-v2`** | Apache-2.0 | 22.7M (91 MB) | NDCG@10 74.30 on TREC DL 2019; 1,800 pairs/s on a V100 |
| B: `BAAI/bge-reranker-base` | MIT | ~0.3B | No English retrieval figure on the card |

B has more than ten times the parameters, and reranking is the slowest stage of a search on a CPU.

### Runtime
- **A: `sentence-transformers`** (6.3.0, Apache-2.0; brings PyTorch and transformers). One library for both models, CPU and GPU. Heavy install. The PyTorch wheel for Windows on PyPI is 132 MB, which indicates a CPU-only build; using the GPU needs the CUDA build from PyTorch's own index.
- B: `fastembed` (0.10.0, Apache-2.0, ONNX Runtime). A lighter install, but it departs from ADR-0001, serves converted copies of the models, and GPU use needs another package.

### Getting the model files
- **A: an explicit command** that downloads both models at a pinned commit. `search` and `embed` only read local files.
- B: automatic download on first use. One step less, but a search could start a network download, and an offline machine fails in a less clear way.

## Decision
- Embeddings: **`BAAI/bge-small-en-v1.5`** at commit `5c38ec7c405ec4b44b94cc5a9bb96e735b38267a`, normalized vectors, with the card's query instruction (`Represent this sentence for searching relevant passages: `) on queries only.
- Reranking: **`cross-encoder/ms-marco-MiniLM-L6-v2`** at commit `233902d25c440f23af6f7d6e94d2946bac0bee0a`.
- Runtime: **`sentence-transformers`**, in an optional dependency group `models`, imported only when a model is loaded. CI installs `.[dev]` and never needs it.
- Files: **`offshore-rag models download`**. Every other command runs with local files only.
- Both models run in 32-bit floating point.

The model names and commits are constants in the code, not settings. Changing one changes the embedding configuration and goes through an ADR.

## Consequences
- Installing for real use is two steps: `pip install -e ".[dev,models]"` and `offshore-rag models download` (about 225 MB of weights). Without them, `search` and `embed` stop and say so.
- About 0.8% of `fixed_words` chunks are embedded only in part. `embed` lists them (AC-003-03) and lexical search still covers them whole.
- The reranking model also reads a limited input, shared by the query and the chunk. The card does not state the limit. `search` reports how many chunks were cut at this stage instead of hiding it.
- The benchmark figures above do not predict quality on this corpus. Spec 004 measures it.
- Revisit if: the real share of cut chunks is near the pessimistic estimate and spec 004 links it to missed results (then option D, or a token cap in the chunker); reranking on a CPU is too slow to use; or queries in Spanish enter the scope.
