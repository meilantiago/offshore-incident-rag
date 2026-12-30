"""Bootstrap interval and exact sign-flip test (AC-004-04, AC-004-06, AC-004-10; task T07)."""

from __future__ import annotations

import random
from collections.abc import Sequence
from fractions import Fraction
from itertools import product

import pytest

from offshore_rag.evaluation.stats import RESAMPLES, Estimate, bootstrap_intervals, sign_flip_p_value

F = Fraction
MIXED = [F(1), F(1, 2), F(0), F(1, 3), F(2, 3), F(0), F(1), F(1, 10)]


def _interval(scores: Sequence[Fraction], *, seed: int = 0) -> Estimate:
    return bootstrap_intervals({"only": scores}, seed=seed)["only"]


# -- bootstrap ----------------------------------------------------------------------------------------------------
def test_ac_004_10_the_same_seed_gives_the_same_interval() -> None:
    """AC-004-10: and the seed is used, because another one can give other limits."""
    assert _interval(MIXED, seed=7) == _interval(MIXED, seed=7)
    assert len({(e.low, e.high) for e in (_interval(MIXED, seed=s) for s in range(8))}) > 1


@pytest.mark.parametrize("score", [F(0), F(1, 3), F(1)])
def test_ac_004_04_equal_scores_give_zero_width(score: Fraction) -> None:
    """AC-004-04: exactly zero, with no rounding."""
    assert _interval([score] * 7) == Estimate(mean=score, low=score, high=score, questions=7)


@pytest.mark.parametrize("seed", range(5))
@pytest.mark.parametrize(
    ("ones", "low", "high"), [(5, F(2, 10), F(8, 10)), (6, F(3, 10), F(9, 10)), (4, F(1, 10), F(7, 10))]
)
def test_ac_004_04_interval_of_a_known_case(ones: int, low: Fraction, high: Fraction, seed: int) -> None:
    """AC-004-04: the number of ones in a resample of ten is Binomial(10, ones / 10).

    For 5: P(X <= 1) = 0.011 and P(X <= 2) = 0.055, so the 2.5th percentile is 2 and, by symmetry, the 97.5th is 8.
    For 6: P(X <= 2) = 0.012, P(X <= 3) = 0.055, P(X <= 8) = 0.954 and P(X <= 9) = 0.994: 3 and 9. For 4, mirrored.
    """
    scores = [F(1)] * ones + [F(0)] * (10 - ones)

    assert _interval(scores, seed=seed) == Estimate(F(ones, 10), low, high, 10)


def test_ac_004_06_differences_can_be_negative() -> None:
    """AC-004-06: five of ten questions that get worse by 1, the known case with the sign changed."""
    value = _interval([F(-1)] * 5 + [F(0)] * 5)

    assert (value.mean, value.low, value.high) == (F(-1, 2), F(-8, 10), F(-2, 10))


def test_series_of_one_group_share_the_resamples() -> None:
    """A series that is always 1/4 above another one has the same interval, moved by 1/4; and the interval of a series
    does not depend on the others of its group."""
    above = [s + F(1, 4) for s in MIXED]

    found = bootstrap_intervals({"a": MIXED, "b": above}, seed=3)

    assert (found["b"].low, found["b"].high) == (found["a"].low + F(1, 4), found["a"].high + F(1, 4))
    assert found["a"] == _interval(MIXED, seed=3)


def test_a_group_without_questions_or_with_different_ones_is_an_error() -> None:
    with pytest.raises(ValueError, match="no questions"):
        bootstrap_intervals({"a": []})
    with pytest.raises(ValueError, match="no questions"):
        bootstrap_intervals({})
    with pytest.raises(ValueError, match="same questions"):
        bootstrap_intervals({"a": [F(1)], "b": [F(1), F(0)]})


def test_the_number_of_resamples_is_the_one_of_the_plan() -> None:
    assert RESAMPLES == 10_000


# -- sign-flip test -----------------------------------------------------------------------------------------------
def _enumerated(differences: Sequence[Fraction]) -> Fraction:
    """The share of the 2^n ways to choose the signs whose sum is at least as far from zero as the observed one."""
    observed = abs(sum(differences, F(0)))
    sums = [
        sum((s * d for s, d in zip(signs, differences, strict=True)), F(0))
        for signs in product((1, -1), repeat=len(differences))
    ]
    return F(sum(abs(s) >= observed for s in sums), len(sums))


def test_ac_004_06_p_value_equals_full_enumeration() -> None:
    """AC-004-06: on small random sets of fractions, zeros and repeated values included."""
    rng = random.Random(4)
    for _ in range(150):
        size = rng.randint(1, 9)
        differences = [F(rng.randint(-6, 6), rng.choice((1, 2, 3, 5, 6))) for _ in range(size)]

        assert sign_flip_p_value(differences) == _enumerated(differences), differences


def test_ac_004_06_six_equal_changes() -> None:
    """AC-004-06: 2/64, also among questions without a change."""
    assert sign_flip_p_value([F(1)] * 6) == F(2, 64)
    assert sign_flip_p_value([F(1, 3)] * 6 + [F(0)] * 40) == F(2, 64)


def test_ac_004_06_the_size_of_each_difference_counts() -> None:
    """AC-004-06: (1/2, 1) gives 3/2, 1/2, -1/2 and -3/2, and (1, 1, -1) only odd sums."""
    assert sign_flip_p_value([F(1, 2), F(1)]) == F(1, 2)
    assert sign_flip_p_value([F(1), F(1), F(-1)]) == 1


@pytest.mark.parametrize("differences", [[], [F(0)], [F(0)] * 50])
def test_ac_004_06_no_difference_gives_one(differences: list[Fraction]) -> None:
    """AC-004-06."""
    assert sign_flip_p_value(differences) == 1


def test_ac_004_06_the_sign_of_the_difference_does_not_change_the_p_value() -> None:
    """AC-004-06: the test is two-sided."""
    differences = [F(1), F(1, 2), F(-1, 3), F(1), F(0), F(2, 3)]

    assert sign_flip_p_value([-d for d in differences]) == sign_flip_p_value(differences) < 1


def test_the_p_value_is_exact_for_many_questions() -> None:
    assert sign_flip_p_value([F(1, 6)] * 300) == F(2, 2**300)
