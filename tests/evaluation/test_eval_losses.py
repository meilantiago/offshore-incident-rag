"""AC-004-07, AC-004-08: where passages were lost, and golden questions that the corpus does not support.

The corpus "two searches" and its rankings are described in tests/support/evaluation.py.
"""

from __future__ import annotations

import re

import pytest

from tests.support.evaluation import (
    STRATEGIES,
    EvalEnv,
    Item,
    about_two_searches,
    add_ladder,
    add_two_searches,
    assert_metric,
    by_stage,
    make_item,
    metric,
    missed,
    ranks,
    step,
    unsupported,
    without_times,
)
from tests.support.retrieval import assert_notice_in_text, notice, notice_codes, numbers
from tests.support.structure import FIXED

# The results: lex06, sem06, lex01, sem01, lex02, sem02, lex03, sem03, lex04, sem04 | lex05, sem05.
# recall@10 of each question         lexical  semantic  fusion  reranking   found at rank
QUESTIONS: list[Item] = [
    about_two_searches("a", "lex01"),  # 1        0        1       1        3
    about_two_searches("b", "sem02"),  # 0        1        1       1        6
    about_two_searches("c", "lex06"),  # 1        0        0       1        1 (11th after fusion)
    about_two_searches("d", "lex05"),  # 1        0        1       0        11 (9th after fusion)
    about_two_searches("e", "sem08"),  # 0        1        0       0        cut by the fusion, which keeps 12
    about_two_searches("f", "far01"),  # 0        0        0       0        not a candidate; 40 words, limit 30
    about_two_searches("g", "out01"),  # 0        0        0       0        in no chunk
    about_two_searches("h", "sem01", "far02"),  # 0  1/2 1/2     1/2      4 and never
    about_two_searches("i", "sem06"),  # 0        1        0       1        2 (12th after fusion)
    about_two_searches("j", "lex02"),  # 1        0        1       1        5
]
LEXICAL = 4 / 10  # a, c, d, j
SEMANTIC = 3.5 / 10  # b, e, i and half of h
FUSION = 4.5 / 10  # a, b, d, j and half of h
RERANKING = 5.5 / 10  # a, b, c, i, j and half of h


# -- AC-004-07 --------------------------------------------------------------------------------------------------
@pytest.mark.integration
def test_ac_004_07_recall_of_each_stage_and_cause_of_each_miss(ev: EvalEnv) -> None:
    """AC-004-07: per strategy, recall@10 after each stage with its interval, every missed passage with one cause and
    whether its chunk was embedded only in part, and the share of short results."""
    add_two_searches(ev)
    ev.ready(*QUESTIONS)

    _, report = ev.evaluate()

    for strategy in STRATEGIES:  # both have the same chunks here
        stages = by_stage(report, strategy)
        assert set(stages) == {"lexical", "semantic", "fusion", "reranking"}
        for stage, mean in (
            ("lexical", LEXICAL), ("semantic", SEMANTIC), ("fusion", FUSION), ("reranking", RERANKING),
        ):  # fmt: skip
            assert_metric(stages[stage], mean, 10, f"{strategy} {stage}")
            assert stages[stage]["low"] < mean < stages[stage]["high"]
        assert_metric(metric(report, strategy, "recall_at_10"), RERANKING, 10)
        assert ranks(report, strategy) == {
            "a": [3], "b": [6], "c": [1], "d": [11], "e": [None], "f": [None], "g": [None], "h": [4, None],
            "i": [2], "j": [5],
        }  # fmt: skip
        assert missed(report, strategy) == {
            ("d", 1): ("ranked_lower", False),
            ("e", 1): ("ranked_lower", False),
            ("f", 1): ("not_a_candidate", True),
            ("g", 1): ("in_no_chunk", False),
            ("h", 2): ("not_a_candidate", False),
        }
        # Of the first ten results of every question, lex03 has 17 words, sem03 has 18 and lex04 has 19.
        assert report["strategies"][strategy]["short_result_share"] == pytest.approx(2 / 10)
        assert report["strategies"][strategy]["median_words_first_10"] == 7 * 24 + 17 + 18 + 19
    assert "rerank_off" not in notice_codes(report)


@pytest.mark.integration
def test_ac_004_07_without_reranking_the_stage_is_left_out(ev: EvalEnv) -> None:
    """AC-004-07: with SEARCH_RERANK=false the report has no reranking stage and says so, and the results are those of
    the fusion: lex01, sem01 … lex05, sem05 | lex06, sem06."""
    add_two_searches(ev)
    ev.setenv("SEARCH_RERANK", "false")
    ev.ready(*QUESTIONS)

    run, report = ev.evaluate()

    stages = by_stage(report, FIXED)
    assert set(stages) == {"lexical", "semantic", "fusion"}
    assert_metric(stages["fusion"], FUSION, 10)
    assert_metric(metric(report, FIXED, "recall_at_10"), FUSION, 10)
    assert missed(report, FIXED) == {
        ("c", 1): ("ranked_lower", False),
        ("e", 1): ("ranked_lower", False),
        ("f", 1): ("not_a_candidate", True),
        ("g", 1): ("in_no_chunk", False),
        ("h", 2): ("not_a_candidate", False),
        ("i", 1): ("ranked_lower", False),
    }
    assert_notice_in_text(run, report, "rerank_off")
    assert report["measured"]["search"]["rerank"] is False


# -- AC-004-08 --------------------------------------------------------------------------------------------------
SUPPORTED = [make_item("first", step(1)), make_item("two", step(2), step(6)), make_item("eleventh", step(11))]


@pytest.mark.integration
def test_ac_004_08_questions_without_support_change_no_figure(ev: EvalEnv) -> None:
    """AC-004-08: the figures are the same with and without them; the report counts them, says that retrieval cannot
    show whether they are refused, and lists them neither as found nor as missed."""
    add_ladder(ev)
    ev.ready(*SUPPORTED)
    _, without = ev.evaluate()
    # Ids before, between and after the others, so that no figure depends on their place.
    ev.write_golden(*SUPPORTED, *(unsupported(i) for i in ("a-unsupported", "k-unsupported", "z-unsupported")))

    run, report = ev.evaluate()

    for part in ("strategies", "comparison", "threshold", "left_out"):
        assert without_times(report[part]) == without_times(without[part]), part
    assert_metric(metric(report, FIXED, "recall_at_10"), 2 / 3, 3)
    counts = report["measured"]["golden_set"]
    assert (counts["items"], counts["evaluated"], counts["unsupported"]) == (6, 3, 3)
    message = notice(report, "unsupported_not_measured")
    assert 3 in numbers(message) and "refus" in message.lower(), message
    assert_notice_in_text(run, report, "unsupported_not_measured")
    assert "unsupported_not_measured" not in notice_codes(without)
    assert "-unsupported" not in str(report["strategies"])


def test_ac_004_08_only_questions_without_support_is_fatal(offline_eval: EvalEnv) -> None:
    """AC-004-08: nothing to measure → fatal, says so and writes no report. It is known from the files alone, so the
    database, which is unreachable here, is not read."""
    offline_eval.write_valid_inputs()
    offline_eval.write_golden(unsupported("no-1"), unsupported("no-2"))
    connection = offline_eval.unreachable_database()

    run = offline_eval.evaluate_fatal()

    assert re.search(r"support", run.output, re.IGNORECASE), run.describe()
    assert re.search(r"measure|evaluate", run.output, re.IGNORECASE), run.describe()
    assert connection.port not in run.output and connection.password not in run.output
    assert offline_eval.models.loaded == []
