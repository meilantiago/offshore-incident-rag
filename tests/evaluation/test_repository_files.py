"""AC-004-02: the evaluation files committed to this repository are valid. It needs no corpus and no database, so a
malformed golden set makes CI fail."""

from __future__ import annotations

import importlib
import tomllib
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

from tests.support.evaluation import MALFORMED, EvalEnv, Files, two_golden_files

REPOSITORY = Path(__file__).resolve().parents[2]


def _golden() -> Any:
    return importlib.import_module("offshore_rag.evaluation.golden")


def _validate_golden_set(directory: Path) -> int:
    """The number of golden items; raises when the set is malformed. Without a golden set there is nothing to check."""
    load_items = _golden().load_items
    files = list(directory.glob("*.toml"))
    if files:
        load_items(directory, reviewed=True)
    return len(files)


def test_ac_004_02_committed_golden_set_is_well_formed() -> None:
    """AC-004-02: `eval/golden/` of this repository loads without problems, or does not exist yet."""
    directory = REPOSITORY / "eval" / "golden"

    assert _validate_golden_set(directory) == len(list(directory.glob("*.toml")))


@pytest.mark.parametrize(("change", "named"), MALFORMED)
def test_ac_004_02_a_malformed_golden_set_would_fail_here(
    offline_eval: EvalEnv, change: Callable[[Files], None], named: tuple[str, ...]
) -> None:
    """AC-004-02: the validation of the test above passes without a golden set and with a valid one, and fails with
    each kind of malformed item."""
    assert _validate_golden_set(offline_eval.golden_dir) == 0
    files = two_golden_files()
    offline_eval.write_files(offline_eval.golden_dir, files)
    assert _validate_golden_set(offline_eval.golden_dir) == 2
    change(files)
    offline_eval.write_files(offline_eval.golden_dir, files)

    with pytest.raises(_golden().GoldenSetError):
        _validate_golden_set(offline_eval.golden_dir)


def test_ac_004_02_committed_thresholds_are_valid() -> None:
    """AC-004-02: `eval/thresholds.toml` of this repository exists, loads, and has the level of the 95% intervals."""
    path = REPOSITORY / "eval" / "thresholds.toml"

    importlib.import_module("offshore_rag.evaluation.thresholds").load_thresholds(path)

    assert tomllib.loads(path.read_text(encoding="utf-8"))["significance"]["level"] == 0.05
