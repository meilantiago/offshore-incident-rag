"""The report of `eval retrieval` (plan.md#Report format): the JSON file, its notices and the printed summary.

It names the golden items by id. Their questions are in neither format.
"""

from __future__ import annotations

import subprocess
from collections import Counter
from collections.abc import Mapping
from dataclasses import asdict, dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

import offshore_rag
from offshore_rag.evaluation.metrics import EQUAL_TEXT_WORDS, FIRST_RESULTS, SHORT_RESULT_WORDS
from offshore_rag.evaluation.run import (
    FIXED_WORDS,
    PRIMARY_METRIC,
    STRUCTURE_AWARE,
    Comparison,
    RetrievalEvaluation,
    StrategyResult,
    mismatch_lines,
)
from offshore_rag.evaluation.stats import CONFIDENCE, RESAMPLES, SEED, Estimate
from offshore_rag.ingestion.report import write_json_report
from offshore_rag.retrieval.search import RRF_CONSTANT, Notice

DIFFERENCE = f"{STRUCTURE_AWARE} - {FIXED_WORDS}"
THRESHOLD_STRATEGY, THRESHOLD_METRIC = FIXED_WORDS, "recall_at_10"
_METRIC_NAMES = {
    "recall_at_5": "recall@5",
    "recall_at_10": "recall@10",
    "mrr_at_10": "MRR@10",
    "recall_at_equal_text": f"recall at equal text ({EQUAL_TEXT_WORDS} words)",
}


# -- version of the code ------------------------------------------------------------------------------------------
@dataclass(frozen=True)
class CodeVersion:
    version: str
    commit: str | None  # None when the package does not run from a git checkout
    modified: bool | None  # the package has changes that are not in the commit


def code_version(package: Path = Path(offshore_rag.__file__).parent) -> CodeVersion:
    """The version of the package, with its commit when `package` is part of a git checkout."""
    # A copy installed inside a repository, as in `.venv`, is not in its commit.
    tracked = _git(package, "ls-files", "--", "__init__.py")
    commit = _git(package, "rev-parse", "HEAD") if tracked else None
    changes = _git(package, "status", "--porcelain", "--", ".") if commit else None
    return CodeVersion(offshore_rag.__version__, commit, None if changes is None else changes != "")


def _git(directory: Path, *args: str) -> str | None:
    """The output of a git command that only reads; None without git or outside a repository."""
    try:
        result = subprocess.run(
            ["git", "--no-optional-locks", "-C", str(directory), *args],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            check=False,
        )
    except FileNotFoundError:
        return None
    return result.stdout.strip() if result.returncode == 0 else None


# -- report -------------------------------------------------------------------------------------------------------
@dataclass(frozen=True)
class EvaluationReport:
    evaluation: RetrievalEvaluation
    code: CodeVersion
    generated_at: datetime

    @property
    def complete(self) -> bool:
        return not self.evaluation.left_out

    @property
    def threshold(self) -> float | None:
        return self.evaluation.inputs.thresholds.recall_at_10

    @property
    def threshold_measured(self) -> Estimate:
        return self.evaluation.strategies[THRESHOLD_STRATEGY].metrics[THRESHOLD_METRIC]

    @property
    def threshold_reached(self) -> bool | None:
        """None without a threshold, or when the report is incomplete."""
        if self.threshold is None or not self.complete:
            return None
        # As floats: 9/10 reaches a threshold of 0.9, although the float 0.9 is slightly above it.
        return float(self.threshold_measured.mean) >= self.threshold

    def notices(self) -> list[Notice]:
        return _notices(self)

    def to_json(self) -> dict[str, Any]:
        e = self.evaluation
        golden = e.inputs.golden
        return {
            "generated_at": self.generated_at.isoformat(),
            "duration_ms": round(e.duration_ms, 1),
            "complete": self.complete,
            "notices": [asdict(n) for n in self.notices()],
            "measured": {
                "golden_set": {
                    "sha256": golden.sha256,
                    "items": len(golden.items),
                    "evaluated": e.evaluated,
                    "unsupported": e.unsupported,
                },
                "corpus": {
                    "documents": e.corpus.documents,
                    "fingerprint": e.corpus.fingerprint,
                    "manifest_not_stored": e.corpus.manifest_not_stored,
                    "stored_not_in_manifest": e.corpus.stored_not_in_manifest,
                },
                "strategies": {name: [dict(p) for p in params] for name, params in e.corpus.strategies.items()},
                "embedding": {
                    "model": e.embedding.model,
                    "revision": e.embedding.revision,
                    "text_form": e.embedding.text_form,
                },
                "reranker": None if e.reranker is None else asdict(e.reranker),
                "search": {**asdict(e.settings), "rrf_constant": RRF_CONSTANT},
                "code": asdict(self.code),
                "statistics": {
                    "seed": SEED,
                    "resamples": RESAMPLES,
                    "confidence": float(CONFIDENCE),
                    "equal_text_words": EQUAL_TEXT_WORDS,
                },
            },
            "left_out": [{"id": m.item_id, "source_url": m.source_url, "cause": m.cause} for m in e.left_out],
            "strategies": {name: _strategy_json(result) for name, result in e.strategies.items()},
            "comparison": {
                "difference": DIFFERENCE,
                "level": e.inputs.thresholds.level,
                **{metric: _comparison_json(metric, value) for metric, value in e.comparison.items()},
            },
            "threshold": {
                "strategy": THRESHOLD_STRATEGY,
                "metric": THRESHOLD_METRIC,
                "value": self.threshold,
                "measured": _estimate_json(self.threshold_measured),
                "reached": self.threshold_reached,
            },
        }


def write_evaluation_report(report: EvaluationReport, data_dir: Path) -> Path:
    """Write `DATA_DIR/reports/retrieval-eval-<UTC timestamp>.json`; a new file per run, never overwriting one."""
    return write_json_report(report.to_json(), data_dir, "retrieval-eval", report.generated_at)


def _estimate_json(value: Estimate) -> dict[str, float | int]:
    return {"mean": float(value.mean), "low": float(value.low), "high": float(value.high), "questions": value.questions}


def _estimates_json(values: Mapping[str, Estimate]) -> dict[str, dict[str, float | int]]:
    return {name: _estimate_json(value) for name, value in values.items()}


def _strategy_json(result: StrategyResult) -> dict[str, Any]:
    return {
        "metrics": _estimates_json(result.metrics),
        "recall_at_10_by_doc_type": _estimates_json(result.recall_at_10_by_doc_type),
        "recall_at_10_by_stage": _estimates_json(result.recall_at_10_by_stage),
        "missed": [{"id": q.item_id, **asdict(miss)} for q in result.questions for miss in q.missed],
        "short_result_share": float(result.short_result_share),
        "median_words_first_10": result.median_words_first_10,
        "ran_out_of_results": result.ran_out_of_results,
        "questions": [
            {"id": q.item_id, "found_ranks": list(q.found_ranks), "first_results": list(q.first_results)}
            for q in result.questions
        ],
        "durations_ms": {stage: round(ms, 1) for stage, ms in result.durations_ms.items()},
    }


def _comparison_json(metric: str, value: Comparison) -> dict[str, Any]:
    return {
        "primary": metric == PRIMARY_METRIC,
        "mean": float(value.estimate.mean),
        "low": float(value.estimate.low),
        "high": float(value.estimate.high),
        "p_value": float(value.p_value),
        "significant": value.significant,
        "fixed_words_better": value.fixed_words_better,
        "structure_aware_better": value.structure_aware_better,
    }


# -- notices ------------------------------------------------------------------------------------------------------
def _notices(report: EvaluationReport) -> list[Notice]:
    """What the reader must know about these figures. They are in the JSON and in the summary."""
    e = report.evaluation
    notices = [
        Notice(
            "multi_incident_not_measured",
            "Questions that ask for every incident of a kind are not measured: the golden set has only questions that "
            "a few passages answer.",
        )
    ]
    if e.unsupported:
        notices.append(
            Notice(
                "unsupported_not_measured",
                f"Golden questions that the corpus does not support: {e.unsupported}. They are in no figure, because "
                "retrieval alone cannot show whether the system refuses them.",
            )
        )
    if not report.complete:
        notices.append(
            Notice(
                "incomplete",
                f"This report is incomplete: {len(e.left_out)} golden item(s) no longer match the corpus and were left "
                "out of both strategies.",
            )
        )
    if flat := _zero_width(e.strategies):
        notices.append(
            Notice(
                "zero_width_interval",
                "Every question has the same score in some figures, so their interval has no width. That does not mean "
                f"certainty: other questions could score differently. The figures are {flat}.",
            )
        )
    if not e.settings.rerank:
        notices.append(
            Notice(
                "rerank_off",
                "Reranking is off: the results are in the order of the fusion of both searches, and there is no figure "
                "for that stage.",
            )
        )
    primary = e.comparison[PRIMARY_METRIC]
    if not primary.significant:
        notices.append(
            Notice(
                "no_difference_shown",
                f"The evaluation did not show a difference between the strategies in {_METRIC_NAMES[PRIMARY_METRIC]}: "
                f"p = {_p_value(primary)}, and the level is {e.inputs.thresholds.level:g}. That does not mean that "
                "they are equal: with this number of questions only a large difference can be shown.",
            )
        )
    if report.threshold is None:
        notices.append(
            Notice("no_threshold", "There is no quality threshold: none is set in `eval/thresholds.toml`."),
        )
    if not report.complete:
        notices.append(
            Notice(
                "threshold_not_applicable",
                "An incomplete report cannot be used to set or check a quality threshold.",
            )
        )
    return notices


def _zero_width(strategies: Mapping[str, StrategyResult]) -> str:
    """The metrics and stages of a whole strategy whose interval has no width. A document type is not one of them:
    with a single question it never has any."""
    found = []
    for strategy, result in strategies.items():
        names = [name for name, value in result.metrics.items() if value.low == value.high]
        names += [
            f"recall_at_10 {stage}" for stage, value in result.recall_at_10_by_stage.items() if value.low == value.high
        ]
        if names:
            found.append(f"{strategy} ({', '.join(names)})")
    return " and ".join(found)


# -- summary ------------------------------------------------------------------------------------------------------
def format_evaluation_summary(report: EvaluationReport) -> str:
    e = report.evaluation
    code = report.code
    commit = (
        "no git checkout" if code.commit is None else f"commit {code.commit}{', modified' if code.modified else ''}"
    )
    lines = [
        "Retrieval evaluation",
        f"Golden items: {len(e.inputs.golden.items)} (evaluated {e.evaluated}, left out {len(e.left_out)}, without "
        f"support in the corpus {e.unsupported})",
        f"Corpus: {e.corpus.documents} documents ({len(e.corpus.manifest_not_stored)} of the manifest not stored, "
        f"{len(e.corpus.stored_not_in_manifest)} stored that are not in it)",
        f"Code: version {code.version}, {commit}",
        f"Figures are means over the questions, with their {float(CONFIDENCE):.0%} interval.",
    ]
    for strategy, result in e.strategies.items():
        lines += ["", *_strategy_lines(strategy, result)]
    lines += ["", f"Difference between the strategies ({DIFFERENCE})"]
    lines += [_comparison_line(metric, value, e.inputs.thresholds.level) for metric, value in e.comparison.items()]
    if report.threshold is not None:
        verdict = {True: "reached", False: "not reached", None: "not checked"}[report.threshold_reached]
        lines += [
            "",
            f"Quality threshold for {_METRIC_NAMES[THRESHOLD_METRIC]} of {THRESHOLD_STRATEGY}: {report.threshold:g}, "
            f"measured {_figure(report.threshold_measured)}: {verdict}",
        ]
    if e.left_out:
        lines += ["", f"Items left out because they do not match the corpus: {len(e.left_out)}"]
        lines += mismatch_lines(e.left_out)
    return "\n".join([*lines, "", *(f"Note: {n.message}" for n in report.notices())])


def _strategy_lines(strategy: str, result: StrategyResult) -> list[str]:
    lines = [f"{strategy} ({len(result.questions)} questions)"]
    lines += [f"  {_METRIC_NAMES[name]}: {_figure(value)}" for name, value in result.metrics.items()]
    lines.append("  recall@10 by document type")
    lines += [
        f"    {doc_type}: {_figure(value)}, {value.questions} question(s)"
        for doc_type, value in result.recall_at_10_by_doc_type.items()
    ]
    lines.append("  recall@10 by search stage")
    lines += [f"    {stage}: {_figure(value)}" for stage, value in result.recall_at_10_by_stage.items()]
    missed = [miss for q in result.questions for miss in q.missed]
    causes = "".join(f", {cause} {count}" for cause, count in sorted(Counter(m.cause for m in missed).items()))
    lines += [
        f"  passages not found in the first {FIRST_RESULTS} results: {len(missed)}{causes}",
        f"    with a chunk embedded only in part: {sum(m.embedded_in_part for m in missed)}",
        f"  share of the first {FIRST_RESULTS} results with {SHORT_RESULT_WORDS} words or fewer: "
        f"{float(result.short_result_share):.1%}",
        f"  median words in the first {FIRST_RESULTS} results: {result.median_words_first_10:g}",
        f"  questions that ran out of results before {EQUAL_TEXT_WORDS} words: {result.ran_out_of_results}",
    ]
    return lines


def _comparison_line(metric: str, value: Comparison, level: float) -> str:
    kind = "primary" if metric == PRIMARY_METRIC else "secondary"
    verdict = "is significant" if value.significant else "is not significant: a difference was not shown"
    e = value.estimate
    return (
        f"  {_METRIC_NAMES[metric]} ({kind}): {float(e.mean):+.3f} [{float(e.low):+.3f}, {float(e.high):+.3f}], "
        f"p = {_p_value(value)}, which at level {level:g} {verdict}. Questions where each did better: "
        f"{FIXED_WORDS} {value.fixed_words_better}, {STRUCTURE_AWARE} {value.structure_aware_better}"
    )


def _p_value(value: Comparison) -> str:
    return f"{float(value.p_value):.4g}"


def _figure(value: Estimate) -> str:
    return f"{float(value.mean):.3f} [{float(value.low):.3f}, {float(value.high):.3f}]"
