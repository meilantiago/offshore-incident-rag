"""The commands of the evaluation: `run_check` compares the golden items with the stored corpus."""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass

from offshore_rag.evaluation.golden import GoldenSet
from offshore_rag.evaluation.matching import SEVERAL_TYPES, Matches, Mismatch, match_items, quoted_hashes
from offshore_rag.evaluation.store import EvaluationStore
from offshore_rag.ingestion.manifest import DOC_TYPES


class EvaluationError(RuntimeError):
    """The corpus cannot be used at all; the message says why and which command fixes it."""


@dataclass(frozen=True)
class CheckSummary:
    """The counts are of the items that match; the ones that do not are only in `mismatches`."""

    by_doc_type: dict[str, int]
    passages: int
    unsupported: int
    mismatches: tuple[Mismatch, ...]

    def format(self) -> str:
        lines = ["Questions that match the corpus, by document type:"]
        lines += [f"  {doc_type}: {count}" for doc_type, count in self.by_doc_type.items()]
        lines.append(f"Their passages: {self.passages}")
        lines.append(f"Questions without support in the corpus: {self.unsupported}")
        if self.mismatches:
            lines.append(f"Items that do not match the corpus: {len(self.mismatches)}")
            lines += [f"  - {m.item_id}: {m.cause}, passage {m.passage}, {m.source_url}" for m in self.mismatches]
        return "\n".join(lines)


def run_check(store: EvaluationStore, golden: GoldenSet) -> CheckSummary:
    """Compare every item with the stored pages. Raises `EvaluationError` if the corpus is empty."""
    matches = _match(store, golden)
    counts = Counter(m.doc_type for m in matches.items)
    shown = [*DOC_TYPES, *([SEVERAL_TYPES] if counts[SEVERAL_TYPES] else [])]
    return CheckSummary(
        by_doc_type={doc_type: counts[doc_type] for doc_type in shown},
        passages=sum(len(m.passages) for m in matches.items),
        unsupported=sum(item.unsupported for item in golden.items),
        mismatches=matches.mismatches,
    )


def _match(store: EvaluationStore, golden: GoldenSet) -> Matches:
    stored = store.document_hashes()
    if not stored:
        raise EvaluationError("the corpus is empty; run `offshore-rag ingest` first")
    documents = store.documents_with_hash(quoted_hashes(golden.items, stored))
    return match_items(golden.items, stored, documents)
