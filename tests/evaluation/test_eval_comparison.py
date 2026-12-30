"""AC-004-06: how `offshore-rag eval retrieval` compares both strategies. The difference is always `structure_aware`
minus `fixed_words`."""

from __future__ import annotations

import json
import re
from collections.abc import Mapping
from typing import Any

import pytest

from tests.support.evaluation import (
    APPROX,
    QUESTION_PREFIX,
    STRATEGIES,
    EvalEnv,
    Item,
    add_ladder,
    assert_metric,
    assert_never_says_equal,
    assert_shows,
    close,
    filler,
    make_item,
    metric,
    page_cuts,
    quote,
    step,
)
from tests.support.retrieval import notice, notice_codes
from tests.support.structure import FIXED, STRUCTURE

pytestmark = pytest.mark.integration

PRIMARY, SECONDARY = "recall_at_equal_text", "recall_at_10"


def _one_sided(ev: EvalEnv, better: str, questions: int, changed: int) -> list[Item]:
    """One page of 20 words per question, plus one that no question is about. `better` has a chunk for every page; the
    other strategy has none for the first `changed` pages. Everything that is in a chunk is among the first ten."""
    assert questions <= 10
    pages = [" ".join(filler(f"note{i:02d}", 20)) for i in range(1, questions + 2)]
    other = STRUCTURE if better == FIXED else FIXED
    every_page = [(i,) for i in range(1, len(pages) + 1)]
    ev.add_report(
        "notes", pages, {better: page_cuts(pages, *every_page), other: page_cuts(pages, *every_page[changed:])}
    )
    return [
        make_item(f"note-{i:02d}", quote("notes", i, " ".join(pages[i - 1].split()[5:15])))
        for i in range(1, questions + 1)
    ]


def _assert_comparison(
    value: Mapping[str, Any], *, primary: bool, mean: float, p_value: float, significant: bool, better: tuple[int, int]
) -> None:
    """`better`: the number of questions where fixed_words and structure_aware did better."""
    assert value["primary"] is primary, value
    assert value["mean"] == close(mean), value
    assert value["low"] - APPROX <= mean <= value["high"] + APPROX, value
    assert value["p_value"] == close(p_value), value
    assert value["significant"] is significant, value
    assert (value["fixed_words_better"], value["structure_aware_better"]) == better, value


@pytest.mark.parametrize("better", STRATEGIES)
def test_ac_004_06_clearly_better_strategy_is_significant_with_the_right_sign(ev: EvalEnv, better: str) -> None:
    """AC-004-06: one strategy finds 8 of 8 passages and the other none → significant, with the right sign.

    Of the 2^8 = 256 ways to choose the signs of eight differences of 1, two give a sum as far from zero as 8:
    p = 2/256. The default searched strategy stays the same, whichever is better.
    """
    ev.ready(*_one_sided(ev, better, questions=8, changed=8))

    run, report = ev.evaluate()

    sign, wins = (1, (0, 8)) if better == STRUCTURE else (-1, (8, 0))
    comparison = report["comparison"]
    assert comparison["difference"] == "structure_aware - fixed_words"
    assert comparison["level"] == 0.05
    for name, primary in ((PRIMARY, True), (SECONDARY, False)):
        _assert_comparison(comparison[name], primary=primary, mean=sign, p_value=2 / 256, significant=True, better=wins)
    assert_metric(metric(report, better, PRIMARY), 1, 8)
    assert "no_difference_shown" not in notice_codes(report)
    assert_shows(run.stdout, 2 / 256)
    assert ev.search_json("Which notes are there?")["strategy"] == FIXED


@pytest.mark.parametrize(
    ("changed", "level", "significant", "low", "high"),
    [
        pytest.param(5, 0.05, False, 0.2, 0.8, id="5 changes"),
        pytest.param(6, 0.05, True, 0.3, 0.9, id="6 changes"),
        pytest.param(6, 0.03125, False, 0.3, 0.9, id="6 changes, p equal to the level"),
        pytest.param(6, 0.01, False, 0.3, 0.9, id="6 changes, stricter level"),
    ],
)
def test_ac_004_06_significant_only_below_the_level(
    ev: EvalEnv, changed: int, level: float, significant: bool, low: float, high: float
) -> None:
    """AC-004-06: the p-value and the level of `eval/thresholds.toml` decide, not the interval.

    Ten questions; `structure_aware` does better in `changed` of them and the others are the same. p = 2 / 2^changed:
    2/32 = 0.0625 for five and 2/64 = 0.03125 for six. The interval of the mean is that of a Binomial(10, changed/10),
    in tenths. For 0.5: P(X <= 1) = 0.011 < 0.025 < P(X <= 2) = 0.055, and symmetric above: 0.2 to 0.8. For 0.6:
    P(X <= 2) = 0.012 < 0.025 < P(X <= 3) = 0.055 and P(X <= 8) = 0.954 < 0.975 < P(X <= 9) = 0.994: 0.3 to 0.9.
    """
    ev.ready(*_one_sided(ev, STRUCTURE, questions=10, changed=changed), level=level)

    run, report = ev.evaluate()

    assert report["comparison"]["level"] == level
    value = report["comparison"][PRIMARY]
    _assert_comparison(
        value, primary=True, mean=changed / 10, p_value=2 / 2**changed, significant=significant, better=(0, changed)
    )
    assert (value["low"], value["high"]) == (close(low), close(high))
    assert ("no_difference_shown" in notice_codes(report)) is not significant
    if not significant:
        _assert_says_not_shown(run.stdout, report)


def test_ac_004_06_identical_rankings_show_no_difference(ev: EvalEnv) -> None:
    """AC-004-06: with the same chunks in both strategies, the difference is zero and not significant, and the report
    does not call the strategies equal."""
    pages = [" ".join(filler(f"note{i:02d}", 20)) for i in range(1, 13)]
    cuts = page_cuts(pages, *((i,) for i in range(1, 13)))
    ev.add_report("notes", pages, {FIXED: cuts, STRUCTURE: cuts})
    ev.ready(
        *(make_item(f"note-{i}", quote("notes", i, " ".join(pages[i - 1].split()[5:15]))) for i in (1, 4, 7, 11, 12))
    )

    run, report = ev.evaluate()

    for name, primary in ((PRIMARY, True), (SECONDARY, False)):
        value = report["comparison"][name]
        _assert_comparison(value, primary=primary, mean=0, p_value=1, significant=False, better=(0, 0))
        assert (value["low"], value["high"]) == (0, 0)
    assert_metric(metric(report, FIXED, SECONDARY), 3 / 5, 5)
    _assert_says_not_shown(run.stdout, report)


def _assert_says_not_shown(summary: str, report: dict[str, Any]) -> None:
    """The evaluation "did not show a difference", in the report and in the summary, and never "they are equal"."""
    message = notice(report, "no_difference_shown")
    assert re.search(r"\bnot show\b.*\bdifference\b", message, re.IGNORECASE), message
    assert " ".join(message.split()) in " ".join(summary.split()), summary
    assert_never_says_equal(summary)
    assert_never_says_equal(json.dumps(report))


def test_ac_004_06_sizes_of_the_differences_count(ev: EvalEnv) -> None:
    """AC-004-06: the paired test uses the difference of each question, not only its sign.

    On the ladder, recall@10 changes in two of three questions: "types" from 1/2 to 1 and "eleventh" from 0 to 1. The
    sums over the signs of (1/2, 1) are 3/2, 1/2, -1/2 and -3/2: two of four are as far from zero as 3/2, p = 1/2.
    At equal text both strategies find everything.
    """
    add_ladder(ev)
    ev.ready(
        make_item("first", step(1)), make_item("types", step(3), step(12)), make_item("eleventh", step(11))
    )  # fmt: skip

    _, report = ev.evaluate()

    _assert_comparison(
        report["comparison"][SECONDARY], primary=False, mean=1.5 / 3, p_value=1 / 2, significant=False, better=(0, 2)
    )
    _assert_comparison(report["comparison"][PRIMARY], primary=True, mean=0, p_value=1, significant=False, better=(0, 0))


# -- equal text ---------------------------------------------------------------------------------------------------
def test_ac_004_06_equal_text_gives_both_strategies_the_same_words(ev: EvalEnv) -> None:
    """AC-004-06: the primary comparison reads 2,500 words of each strategy, and not ten results of each.

    Twelve pages of 250 words: 12 chunks of 250 in `fixed_words` and 24 of 125 in `structure_aware`. The reranker puts
    the 12 upper halves first and then the 12 lower ones, and a whole page takes the place of its upper half.
    - 2,500 words are the first 10 pages of `fixed_words`, and the first 20 halves of `structure_aware`: the 12 upper
      ones and the lower ones of pages 1 to 8.
    - The first ten results have 10 x 250 = 2,500 words and 10 x 125 = 1,250 words.
    """
    pages = [
        " ".join([f"upper{n:02d}", *filler(f"up{n:02d}", 124), f"lower{n:02d}", *filler(f"low{n:02d}", 124)])
        for n in range(1, 13)
    ]
    ev.add_report(
        "halves",
        pages,
        {
            FIXED: page_cuts(pages, *((n,) for n in range(1, 13))),
            STRUCTURE: [(i * 125, i * 125 + 125) for i in range(24)],
        },
    )
    ev.models.preferred = tuple(f"{half}{n:02d}" for half in ("upper", "lower") for n in range(1, 13))

    def half(name: str, page: int) -> Item:
        start = 0 if name == "upper" else 125
        text = " ".join(pages[page - 1].split()[start : start + 10])
        return make_item(f"{name}-{page}", quote("halves", page, text))

    #                fixed: rank, @10, equal text    structure: rank, @10, equal text    difference: @10, equal text
    # upper-10       10  1  1                        10  1  1                             0   0
    # upper-11       11  0  0                        11  0  1                             0  +1
    # upper-12       12  0  0                        12  0  1                             0  +1
    # lower-8         8  1  1                        20  0  1                            -1   0
    # lower-9         9  1  1                        21  0  0                            -1  -1
    ev.ready(half("upper", 10), half("upper", 11), half("upper", 12), half("lower", 8), half("lower", 9))

    run, report = ev.evaluate()

    assert_metric(metric(report, FIXED, PRIMARY), 3 / 5, 5)
    assert_metric(metric(report, STRUCTURE, PRIMARY), 4 / 5, 5)
    # Primary, signs of (+1, +1, -1): every sum is odd, so all are at least as far from zero as 1, p = 1.
    _assert_comparison(
        report["comparison"][PRIMARY], primary=True, mean=1 / 5, p_value=1, significant=False, better=(1, 2)
    )
    # Secondary, signs of (-1, -1): -2, 0, 0 and 2, p = 2/4. It favours the larger chunks.
    _assert_comparison(
        report["comparison"][SECONDARY], primary=False, mean=-2 / 5, p_value=1 / 2, significant=False, better=(2, 0)
    )
    words = {s: report["strategies"][s]["median_words_first_10"] for s in STRATEGIES}
    assert words == {FIXED: 2500, STRUCTURE: 1250}
    assert [report["strategies"][s]["ran_out_of_results"] for s in STRATEGIES] == [0, 0]
    for count in ("2500", "1250"):
        assert count in run.stdout.replace(",", ""), run.describe()
    assert re.search(r"secondary", run.stdout, re.IGNORECASE), run.describe()


def _one_page_in_order(ev: EvalEnv, sizes: Mapping[str, tuple[int, ...]]) -> list[str]:
    """One page cut in consecutive chunks of these sizes, which are also the order of the results."""
    words = filler("ledger", max(sum(s) for s in sizes.values()))
    cuts = {
        strategy: [(sum(counts[:i]), sum(counts[: i + 1])) for i in range(len(counts))]
        for strategy, counts in sizes.items()
    }
    ev.add_report("ledger", [" ".join(words)], cuts)
    return words


def _about_words(words: list[str], *starts: int) -> list[Item]:
    return [
        make_item(f"from-{i}", quote("ledger", 1, " ".join(words[i : i + 10])), question=f"{QUESTION_PREFIX} at {i}?")
        for i in starts
    ]


def test_ac_004_06_reading_stops_at_the_first_result_that_does_not_fit(ev: EvalEnv) -> None:
    """AC-004-06: results are read in order while the total stays within 2,500 words.

    `fixed_words`: 2,000, then 600 does not fit, and the 100 after it are not read although they would fit.
    `structure_aware`: 2,000 + 500 = 2,500 fit, and the last 200 do not.
    """
    words = _one_page_in_order(ev, {FIXED: (2000, 600, 100), STRUCTURE: (2000, 500, 200)})
    ev.ready(*_about_words(words, 5, 2005, 2650))

    _, report = ev.evaluate()

    assert_metric(metric(report, FIXED, SECONDARY), 1, 3)
    assert_metric(metric(report, FIXED, PRIMARY), 1 / 3, 3)
    assert_metric(metric(report, STRUCTURE, PRIMARY), 2 / 3, 3)
    assert [report["strategies"][s]["ran_out_of_results"] for s in STRATEGIES] == [0, 0]


def test_ac_004_06_questions_that_ran_out_of_results_are_counted(ev: EvalEnv) -> None:
    """AC-004-06: all the results of `fixed_words` have 1,000 + 1,400 = 2,400 words, so both questions ran out before
    2,500. Those of `structure_aware` have 1,000 + 1,500 = 2,500, which is enough."""
    words = _one_page_in_order(ev, {FIXED: (1000, 1400), STRUCTURE: (1000, 1500)})
    ev.ready(*_about_words(words, 5, 1005))

    _, report = ev.evaluate()

    assert report["strategies"][FIXED]["ran_out_of_results"] == 2
    assert report["strategies"][STRUCTURE]["ran_out_of_results"] == 0
    assert report["strategies"][FIXED]["median_words_first_10"] == 2400
