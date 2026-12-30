"""Loading of `eval/thresholds.toml` (AC-004-09, AC-004-11; task T02)."""

from __future__ import annotations

from pathlib import Path

import pytest

from offshore_rag.evaluation.thresholds import Thresholds, ThresholdsError, load_thresholds

LEVEL = "[significance]\nlevel = 0.05\n"


def _load(tmp_path: Path, text: str) -> Thresholds:
    path = tmp_path / "thresholds.toml"
    path.write_text(text, encoding="utf-8")
    return load_thresholds(path)


def test_no_threshold_set(tmp_path: Path) -> None:
    assert _load(tmp_path, LEVEL) == Thresholds(level=0.05, recall_at_10=None)
    assert _load(tmp_path, LEVEL + "[retrieval.fixed_words]\n# recall_at_10 = 0.5\n").recall_at_10 is None


@pytest.mark.parametrize("value", [0, 0.5, 1])
def test_threshold_is_read(tmp_path: Path, value: float) -> None:
    assert _load(tmp_path, f"{LEVEL}[retrieval.fixed_words]\nrecall_at_10 = {value}\n").recall_at_10 == value


@pytest.mark.parametrize(
    ("text", "named"),
    [
        ("", "significance"),
        ("[significance]\n", "level"),
        ('[significance]\nlevel = "0.05"\n', "level"),
        ("[significance]\nlevel = 0\n", "level"),
        ("[significance]\nlevel = 1\n", "level"),
        ("[significance]\nlevel = -0.1\n", "level"),
        ("[significance]\nlevel = nan\n", "level"),
        (LEVEL + "[retrieval.fixed_words]\nrecall_at_10 = 1.2\n", "recall_at_10"),
        (LEVEL + "[retrieval.fixed_words]\nrecall_at_10 = -0.1\n", "recall_at_10"),
        (LEVEL + "[retrieval.fixed_words]\nrecall_at_10 = true\n", "recall_at_10"),
        (LEVEL + "[retrieval.fixed_words]\nrecal_at_10 = 0.5\n", "recal_at_10"),
        (LEVEL + "[retrieval.fixed_word]\nrecall_at_10 = 0.5\n", "fixed_word"),
        (LEVEL + "[extra]\n", "extra"),
        ("[significance\n", "TOML"),
    ],
)
def test_unusable_file_is_an_error(tmp_path: Path, text: str, named: str) -> None:
    with pytest.raises(ThresholdsError) as e:
        _load(tmp_path, text)
    assert "thresholds.toml" in str(e.value) and named in str(e.value)


def test_missing_file_is_an_error(tmp_path: Path) -> None:
    with pytest.raises(ThresholdsError, match=r"thresholds\.toml"):
        load_thresholds(tmp_path / "thresholds.toml")
