"""AC-004-04, AC-004-05: the metrics of `offshore-rag eval retrieval` and when a passage counts as found."""

from __future__ import annotations

import re

import pytest

from tests.support.evaluation import (
    METRICS,
    NOWHERE,
    QUESTION_PREFIX,
    STRATEGIES,
    EvalEnv,
    about_two_searches,
    add_ladder,
    add_two_searches,
    assert_metric,
    assert_shows,
    close,
    filler,
    from_page,
    intervals,
    make_item,
    metric,
    missed,
    page_cuts,
    quote,
    ranks,
    step,
)
from tests.support.ingest import EXIT_OK, assert_exit, sha256
from tests.support.retrieval import assert_notice_in_text, notice, notice_codes, numbers, result_ids
from tests.support.structure import FIXED, IMAGE_PAGE_DISTRICT, STRUCTURE, serve_docs, set_strategies

pytestmark = pytest.mark.integration


# -- AC-004-04 --------------------------------------------------------------------------------------------------
# On the ladder (tests/support/evaluation.py), step(n) is at rank n in `fixed_words` and ceil(n/2) in `structure_aware`.
LADDER_ITEMS = [
    make_item("first", step(1)),
    make_item("two-passages", step(2), step(6)),
    make_item("nowhere", step(NOWHERE)),
    make_item("tenth", step(10)),
    make_item("two-types", step(3), step(12)),  # a district report and a Safety Alert
    make_item("eleventh", step(11)),
]
LADDER_RANKS = {
    FIXED: {
        "first": [1], "two-passages": [2, 6], "nowhere": [None],
        "tenth": [10], "two-types": [3, 12], "eleventh": [11],
    },
    STRUCTURE: {
        "first": [1], "two-passages": [1, 3], "nowhere": [None],
        "tenth": [5], "two-types": [2, 6], "eleventh": [6],
    },
}  # fmt: skip
# Six questions, in the order of LADDER_ITEMS. All the chunks together have 240 words, so every passage that is in a
# chunk is found at equal text.
LADDER_METRICS = {
    FIXED: {
        "recall_at_5": 2 / 6,  # 1 + 1/2 + 0 + 0 + 1/2 + 0
        "recall_at_10": 3.5 / 6,  # 1 + 1 + 0 + 1 + 1/2 + 0
        "mrr_at_10": 29 / 90,  # (1 + 1/2 + 0 + 1/10 + 1/3 + 0) / 6 = (58/30) / 6
        "recall_at_equal_text": 5 / 6,  # all but "nowhere"
    },
    STRUCTURE: {
        "recall_at_5": 3.5 / 6,  # 1 + 1 + 0 + 1 + 1/2 + 0
        "recall_at_10": 5 / 6,  # all but "nowhere"
        "mrr_at_10": 43 / 90,  # (1 + 1 + 0 + 1/5 + 1/2 + 1/6) / 6 = (86/30) / 6
        "recall_at_equal_text": 5 / 6,
    },
}


def test_ac_004_04_metrics_equal_the_values_worked_out_by_hand(ev: EvalEnv) -> None:
    """AC-004-04: recall@5, recall@10, MRR@10 and recall at equal text of both strategies, with their intervals and the
    number of questions, in the report and in the summary; recall@10 also per document type."""
    add_ladder(ev)
    ev.ready(*LADDER_ITEMS)

    run, report = ev.evaluate(EXIT_OK)

    assert report["complete"] is True and report["left_out"] == []
    for strategy in STRATEGIES:
        assert ranks(report, strategy) == LADDER_RANKS[strategy]
        for name in METRICS:
            value = metric(report, strategy, name)
            assert_metric(value, LADDER_METRICS[strategy][name], 6, f"{strategy} {name}")
            for figure in ("mean", "low", "high"):
                assert_shows(run.stdout, value[figure])
        assert strategy in run.stdout
    for name in (
        r"recall[ _]?(@|at)[ _]?5\b",
        r"recall[ _]?(@|at)[ _]?10\b",
        r"mrr[ _]?(@|at)[ _]?10\b",
        r"equal[ _]text",
    ):
        assert re.search(name, run.stdout, re.IGNORECASE), f"{name} is not in the summary\n{run.describe()}"
    assert 6 in numbers(run.stdout), "the number of questions"

    # fixed_words. District report: "first" 1, "two-passages" 1, "nowhere" 0. Panel: "tenth" 1. Alert: "eleventh" 0.
    by_type = report["strategies"][FIXED]["recall_at_10_by_doc_type"]
    expected = {
        "district_report": (2 / 3, 3), "panel_report": (1, 1), "safety_alert": (0, 1), "several": (1 / 2, 1),
    }  # fmt: skip
    assert set(by_type) == set(expected)
    for doc_type, (mean, questions) in expected.items():
        assert_metric(by_type[doc_type], mean, questions, doc_type)


def test_ac_004_04_interval_is_resampled_by_question(ev: EvalEnv) -> None:
    """AC-004-04: the 95% bootstrap interval, with the question and not the passage as the unit.

    Five questions score 1 with one passage each and five score 0 with three passages each. The number of ones in a
    resample of ten questions is Binomial(10, 1/2): P(X <= 1) = 0.011 and P(X <= 2) = 0.055, so the 2.5th percentile is
    2 of 10 and, by symmetry, the 97.5th is 8 of 10, far from a limit for any seed. Resampling the 20 passages would
    give a mean of 5/20.
    """
    add_ladder(ev)
    ev.ready(
        *(make_item(f"found-{r}", step(r)) for r in (1, 2, 3, 4, 5)),
        *(make_item(f"lost-{i}", step(11), step(12), step(NOWHERE)) for i in range(5)),
    )

    _, report = ev.evaluate()

    value = metric(report, FIXED, "recall_at_10")
    assert_metric(value, 0.5, 10)
    assert (value["low"], value["high"]) == (close(0.2), close(0.8))


@pytest.mark.parametrize(
    ("rerank", "candidates"), [("true", 12), ("false", 12), ("true", 3)], ids=["default", "rerank off", "3 candidates"]
)
def test_ac_004_04_measures_the_results_of_search(ev: EvalEnv, rerank: str, candidates: int) -> None:
    """AC-004-04: the first ten results measured are the ones `search` returns for the same question, strategy and
    settings, also when SEARCH_CANDIDATES is below the ten results that are read."""
    add_two_searches(ev)
    ev.setenv("SEARCH_CANDIDATES", candidates)
    ev.setenv("SEARCH_RERANK", rerank)
    questions = {
        "both": f"{QUESTION_PREFIX}: did the flames reach the turnbuckle?",
        "lexical": f"{QUESTION_PREFIX}: who bought the turnbuckle?",
        "semantic": f"{QUESTION_PREFIX}: when were the flames seen?",
        "neither": f"{QUESTION_PREFIX}: who signed the form?",
    }
    ev.ready(*(make_item(i, from_page("lex01"), question=q) for i, q in questions.items()))

    _, report = ev.evaluate()

    assert report["measured"]["search"]["rerank"] is (rerank == "true")
    for strategy in STRATEGIES:
        measured = {q["id"]: q["first_results"] for q in report["strategies"][strategy]["questions"]}
        searched = {i: result_ids(ev.search_json(q, "--strategy", strategy)) for i, q in questions.items()}
        assert all(len(found) == 10 for found in searched.values())
        assert len({tuple(found) for found in searched.values()}) > 1, "the questions have different results"
        assert measured == searched


def test_ac_004_04_says_what_is_not_measured(ev: EvalEnv) -> None:
    """AC-004-04: questions that ask for every incident of a kind are not measured, and every report says so."""
    add_ladder(ev)
    ev.ready(*LADDER_ITEMS)

    run, report = ev.evaluate()

    assert_notice_in_text(run, report, "multi_incident_not_measured")
    assert "incident" in notice(report, "multi_incident_not_measured").lower()


def test_ac_004_04_zero_width_is_not_certainty(ev: EvalEnv) -> None:
    """AC-004-04: when every question has the same score the interval has no width, and the report says that this does
    not mean certainty."""
    add_ladder(ev)
    ev.ready(make_item("one", step(1)), make_item("two", step(2)), make_item("three", step(3)))

    run, report = ev.evaluate()

    value = metric(report, FIXED, "recall_at_10")
    assert (value["mean"], value["low"], value["high"]) == (1, 1, 1)
    assert "certain" in notice(report, "zero_width_interval").lower()
    assert_notice_in_text(run, report, "zero_width_interval")


def test_ac_004_04_no_zero_width_notice_when_every_interval_has_width(ev: EvalEnv) -> None:
    """AC-004-04: the notice is about the figures of the report and is not a fixed text. Without the first lexical
    chunk in `structure_aware`, the scores of the questions differ in every figure, the comparison included."""
    add_two_searches(ev, without={STRUCTURE: ("lex01",)})
    ev.ready(
        *(
            about_two_searches(f"q-{label}", label)
            for label in ("lex01", "lex02", "lex05", "lex06", "sem02", "sem06", "sem08", "far01", "out01")
        )
    )

    _, report = ev.evaluate()

    found = dict(intervals(report))
    assert len(found) >= 2 * len(METRICS) + 2
    assert [path for path, value in found.items() if not value["low"] < value["high"]] == []
    assert "zero_width_interval" not in notice_codes(report)


# -- AC-004-05 --------------------------------------------------------------------------------------------------
SHARED = "a hatch cover slid off the skid and hit the rail"


def _cutting_corpus(ev: EvalEnv) -> None:
    """Six pages cut in 11 chunks for `fixed_words`, of which a search with 10 candidates returns the first ten.

    `ev.models.preferred` gives their ranks, in brackets. south and mirror tie in the reranker double, because they have
    the same text, and the fusion order puts south first:
    - north, page 1: words 0-24 [6], 20-44 [3] and 45-59 [9]; page 2: words 0-19 [2] and 20-39 [7];
    - south: the shared sentence and more [4]; mirror: the same file at another URL [5];
    - east: another file with the same sentence [1];
    - west: words 0-19 [10], 20-39 [8] and 40-59, the eleventh chunk, which is not returned.
    `structure_aware` has one chunk per page: east 1, north p. 2 2, north p. 1 3, south 4, mirror 5 and west 6.
    """
    north = [" ".join(filler("north", 60)), " ".join(filler("shore", 40))]
    south = f"{SHARED} {' '.join(filler('south', 10))}"
    east = f"{SHARED} {' '.join(filler('east', 10))}"
    west = " ".join(filler("west", 60))
    ev.add_report(
        "north", north, {FIXED: [(0, 25), (20, 45), (45, 60), (60, 80), (80, 100)], STRUCTURE: [(0, 60), (60, 100)]}
    )
    whole = {FIXED: [(0, 21)], STRUCTURE: [(0, 21)]}
    ev.add_report("south", [south], whole)
    ev.add_report("east", [east], whole)
    ev.add_report("mirror", [south], whole, sha=sha256(b"south"))
    ev.add_report("west", [west], {FIXED: [(0, 20), (20, 40), (40, 60)], STRUCTURE: [(0, 60)]})
    ev.setenv("SEARCH_CANDIDATES", 10)


def test_ac_004_05_when_a_passage_counts_as_found(ev: EvalEnv) -> None:
    """AC-004-05: whole in a chunk → rank of the first such chunk; split → the rank that completes it, or never; the
    same words in another document do not count, and the same file at another URL does."""
    _cutting_corpus(ev)
    ev.models.preferred = (
        "eastw0000", "shorew0000", "northw0040", "southw0000", "northw0000", "shorew0030", "westw0030", "northw0050",
        "westw0000",
    )  # fmt: skip
    ev.ready(
        make_item("whole-in-two", quote("north", 1, "northw0021 northw0022 northw0023")),
        make_item("split", quote("north", 2, " ".join(filler("shore", 40)[15:25]))),
        make_item("half-returned", quote("west", 1, " ".join(filler("west", 60)[35:45]))),
        make_item("same-words", quote("south", 1, SHARED)),
        make_item("same-file", quote("mirror", 1, SHARED, sha=sha256(b"south"))),
    )

    _, report = ev.evaluate()

    assert ranks(report, FIXED) == {
        "whole-in-two": [3],  # words 21-23 are in the chunks at 3 and at 6
        "split": [7],  # half at 2 and half at 7
        "half-returned": [None],  # words 35-39 at 8; words 40-44 are not returned
        "same-words": [4],  # east, at 1, is another document
        "same-file": [4],  # quoted from mirror, which is at 5, and found in south, the same file
    }
    assert ranks(report, STRUCTURE) == {
        "whole-in-two": [3], "split": [2], "half-returned": [6], "same-words": [4], "same-file": [4],
    }  # fmt: skip
    assert_metric(metric(report, FIXED, "recall_at_10"), 4 / 5, 5)


def test_ac_004_05_parts_of_two_occurrences_do_not_add_up(ev: EvalEnv) -> None:
    """AC-004-05: a sentence printed twice on the page is found with either occurrence, but only when all the parts
    are of the same one. Two chunks with the same text are told apart by their position."""
    page = "opening the lamp stayed on between the lamp stayed on ending"  # the sentence: words 1-4 and 6-9
    cuts = [(0, 3), (3, 6), (6, 8), (8, 11)]
    ev.add_report("lamp", [page], {FIXED: cuts, STRUCTURE: page_cuts([page], (1,))})
    ev.models.preferred = ("opening", "ending", "the lamp")
    ev.ready(make_item("repeated", quote("lamp", 1, "the lamp stayed on")))

    _, report = ev.evaluate()

    # 1: "opening the lamp" (first half of the first), 2: "stayed on ending" (second half of the second),
    # 3: "the lamp" (first half of the second, which is now complete), 4: "stayed on between".
    assert ranks(report, FIXED) == {"repeated": [3]}
    assert ranks(report, STRUCTURE) == {"repeated": [1]}


def test_ac_004_05_text_removed_by_a_strategy_is_not_found_and_the_question_stays(pipeline_eval: EvalEnv) -> None:
    """AC-004-05: with the real chunkers on a synthetic Form 2010, a quote that includes a page-header line is whole in
    `fixed_words` and in no chunk of `structure_aware`, which removes that line. The question is still counted."""
    ev = pipeline_eval
    [url] = serve_docs(ev.bsee, [IMAGE_PAGE_DISTRICT])
    set_strategies(ev.bsee, STRATEGIES)
    assert_exit(ev.bsee.ingest(), EXIT_OK)
    source = {"source_url": url, "sha256": sha256(IMAGE_PAGE_DISTRICT.data()), "page": 2}
    with_header = "17. INVESTIGATION FINDINGS: For Public Release INCIDENT SUMMARY:"
    after_header = "INCIDENT SUMMARY: Imgas000w00 line rig load"
    ev.ready(
        make_item("with-header", {**source, "text": with_header}),
        make_item("after-header", {**source, "text": after_header}),
    )

    _, report = ev.evaluate()

    fixed, structure = ranks(report, FIXED), ranks(report, STRUCTURE)
    assert all(r is not None and r <= 10 for r in (*fixed["with-header"], *fixed["after-header"])), fixed
    assert structure["with-header"] == [None]
    assert structure["after-header"][0] is not None, "words are located although a line before them was removed"
    assert_metric(metric(report, FIXED, "recall_at_10"), 1, 2)
    assert_metric(metric(report, STRUCTURE, "recall_at_10"), 1 / 2, 2)
    assert missed(report, STRUCTURE) == {("with-header", 1): ("in_no_chunk", False)}
