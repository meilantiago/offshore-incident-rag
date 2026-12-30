"""Intervals and the paired test of the evaluation, with the standard library only (ADR-0006, plan.md#Statistics).

Scores are exact fractions. They are brought to a common denominator and added as integers, so equal scores give an
interval of exactly zero width and sums that are equal count as equal.
"""

from __future__ import annotations

import random
from collections import Counter
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from fractions import Fraction
from math import lcm

SEED = 0
RESAMPLES = 10_000
CONFIDENCE = Fraction(95, 100)


@dataclass(frozen=True)
class Estimate:
    """The mean of a score over the questions, with its bootstrap interval."""

    mean: Fraction
    low: Fraction
    high: Fraction
    questions: int


def bootstrap_intervals(series: Mapping[str, Sequence[Fraction]], *, seed: int = SEED) -> dict[str, Estimate]:
    """Percentile bootstrap of the mean of each series.

    A series has one score per question. All of them are about the same questions in the same order, and share the
    resamples. Raises `ValueError` if there are no questions or the series have different lengths.
    """
    sizes = {len(scores) for scores in series.values()}
    if len(sizes) > 1:
        raise ValueError("the series are not about the same questions")
    size = max(sizes, default=0)
    if size == 0:
        raise ValueError("there are no questions to resample")
    scaled = {name: _as_integers(scores) for name, scores in series.items()}
    sums: dict[str, list[int]] = {name: [] for name in series}
    rng = random.Random(seed)
    for _ in range(RESAMPLES):
        resample = rng.choices(range(size), k=size)
        for name, (values, _) in scaled.items():
            sums[name].append(sum([values[i] for i in resample]))
    cut = int(RESAMPLES * (1 - CONFIDENCE) / 2)  # resamples left out on each side
    estimates = {}
    for name, (values, denominator) in scaled.items():
        ordered = sorted(sums[name])
        total = denominator * size
        estimates[name] = Estimate(
            mean=Fraction(sum(values), total),
            low=Fraction(ordered[cut], total),
            high=Fraction(ordered[-1 - cut], total),
            questions=size,
        )
    return estimates


def sign_flip_p_value(differences: Sequence[Fraction]) -> Fraction:
    """Exact two-sided sign-flip test of paired differences.

    It is the share of all the ways to choose the sign of each difference whose sum is at least as far from zero as the
    observed one. A difference of zero does not change that share.
    """
    values = [v for v in _as_integers(differences)[0] if v]
    ways = Counter({0: 1})  # how many choices of signs give each sum
    for value in values:
        flipped: Counter[int] = Counter()
        for total, count in ways.items():
            flipped[total + value] += count
            flipped[total - value] += count
        ways = flipped
    observed = abs(sum(values))
    extreme = sum(count for total, count in ways.items() if abs(total) >= observed)
    return Fraction(extreme, 2 ** len(values))


def _as_integers(scores: Sequence[Fraction]) -> tuple[list[int], int]:
    """The scores over their common denominator, and that denominator."""
    denominator = lcm(*(s.denominator for s in scores))
    return [int(s * denominator) for s in scores], denominator
