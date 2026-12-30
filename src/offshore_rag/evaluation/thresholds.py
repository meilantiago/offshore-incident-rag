"""`eval/thresholds.toml`: the significance level and the quality threshold (plan.md#Thresholds file)."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from offshore_rag.evaluation import read_toml, validation_problems


@dataclass(frozen=True)
class Thresholds:
    level: float  # a difference is significant when its p-value is below it
    recall_at_10: float | None  # for `fixed_words`; None when no quality threshold is set


class ThresholdsError(Exception):
    """The file is missing or malformed."""


class _Strict(BaseModel):
    # An unknown key is an error: a misspelled threshold would look like "none is set".
    model_config = ConfigDict(extra="forbid", strict=True)


class _Significance(_Strict):
    level: float = Field(gt=0, lt=1)


class _StrategyThresholds(_Strict):
    recall_at_10: float | None = Field(default=None, ge=0, le=1)


class _Retrieval(_Strict):
    fixed_words: _StrategyThresholds = _StrategyThresholds()


class _File(_Strict):
    significance: _Significance
    retrieval: _Retrieval = _Retrieval()


def load_thresholds(path: Path) -> Thresholds:
    """Read and validate the file. Raises `ThresholdsError` naming the file and every problem."""
    try:
        parsed = _File.model_validate(read_toml(path))
    except ValidationError as e:
        raise ThresholdsError(f"{path}: {'; '.join(validation_problems(e))}") from e
    except ValueError as e:
        raise ThresholdsError(f"{path}: {e}") from e
    return Thresholds(parsed.significance.level, parsed.retrieval.fixed_words.recall_at_10)
