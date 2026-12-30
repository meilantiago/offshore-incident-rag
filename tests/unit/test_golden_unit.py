"""Loading and validation of golden items (AC-004-02, AC-004-08, AC-004-09, AC-004-10, AC-004-11; task T02)."""

from __future__ import annotations

import re
from collections.abc import Callable
from datetime import date
from pathlib import Path

import pytest

from offshore_rag.evaluation.golden import GoldenSetError, load_items
from tests.support.evaluation import (
    MALFORMED,
    Files,
    filler,
    made_up_passage,
    make_item,
    reviewed,
    toml_text,
    two_golden_files,
    unsupported,
)


def _write(directory: Path, files: Files) -> Path:
    directory.mkdir(parents=True, exist_ok=True)
    for stem, content in files.items():
        text = content if isinstance(content, str) else toml_text(content)
        (directory / f"{stem}.toml").write_text(text, encoding="utf-8", newline="\n")
    return directory


def _problems(path: Path, *, is_reviewed: bool = True) -> list[str]:
    with pytest.raises(GoldenSetError) as e:
        load_items(path, reviewed=is_reviewed)
    return e.value.problems


@pytest.mark.parametrize(("change", "named"), MALFORMED)
def test_each_malformed_case_is_named(tmp_path: Path, change: Callable[[Files], None], named: tuple[str, ...]) -> None:
    files = two_golden_files()
    change(files)
    with pytest.raises(GoldenSetError) as e:
        load_items(_write(tmp_path, files), reviewed=True)
    for pattern in named:
        assert re.search(pattern, str(e.value), re.IGNORECASE), str(e.value)


def test_all_problems_are_reported_together(tmp_path: Path) -> None:
    files: Files = {
        "a": reviewed(make_item("item-a", made_up_passage(), extra="x")),
        "b": "id = ",
        "c": make_item("item-c"),
    }
    problems = _problems(_write(tmp_path, files))
    for file, detail in (("a.toml", "extra"), ("b.toml", "TOML"), ("c.toml", "passages"), ("c.toml", "reviewed_by")):
        assert any(file in p and detail in p for p in problems), problems
    assert any("a.toml" in p and "item-a" in p for p in problems), problems
    assert any("c.toml" in p and "item-c" in p for p in problems), problems


@pytest.mark.parametrize(
    "fields",
    [{"reviewed_at": "2027-01-10"}, {"unsupported": "yes"}, {"reference_answer": 3}, {"reviewed_by": " "}],
)
def test_wrong_values_of_optional_fields_are_problems(tmp_path: Path, fields: dict[str, object]) -> None:
    item = {**reviewed(make_item("a", made_up_passage())), **fields}
    [key] = fields
    assert any(key in p for p in _problems(_write(tmp_path, {"a": item})))


@pytest.mark.parametrize("page", [0, -1, True])
def test_page_must_be_a_page_number(tmp_path: Path, page: int) -> None:
    item = make_item("a", {**made_up_passage(), "page": page})
    assert any("page" in p for p in _problems(_write(tmp_path, {"a": item}), is_reviewed=False))


def test_review_fields_are_required_only_for_golden_items(tmp_path: Path) -> None:
    directory = _write(tmp_path, {"a": make_item("a", made_up_passage())})
    assert [i.id for i in load_items(directory, reviewed=False).items] == ["a"]
    assert any("reviewed_by" in p for p in _problems(directory))


def test_passage_of_40_words_is_accepted_and_41_rejected(tmp_path: Path) -> None:
    def item(words: int) -> Files:
        return {"a": reviewed(make_item("a", {**made_up_passage(), "text": " ".join(filler("w", words))}))}

    assert load_items(_write(tmp_path, item(40)), reviewed=True).items[0].passages
    assert any("41" in p for p in _problems(_write(tmp_path, item(41))))


def test_items_are_parsed_and_sorted_by_id(tmp_path: Path) -> None:
    files: Files = {
        "z": reviewed(make_item("a-first", made_up_passage(), reference_answer="Made up.")),
        "a": reviewed(unsupported("b-second")),
    }
    first, second = load_items(_write(tmp_path, files), reviewed=True).items
    assert (first.id, first.unsupported, first.reference_answer) == ("a-first", False, "Made up.")
    assert first.passages[0].page == 1 and first.passages[0].source_url.endswith(".pdf")
    assert (first.reviewed_by, first.reviewed_at) == ("Test Curator", date(2027, 1, 10))
    assert (second.id, second.unsupported, second.passages) == ("b-second", True, ())


def test_one_file_can_be_loaded(tmp_path: Path) -> None:
    directory = _write(tmp_path, {"a": make_item("a", made_up_passage()), "b": "broken ="})
    assert [i.id for i in load_items(directory / "a.toml", reviewed=False).items] == ["a"]


@pytest.mark.parametrize("state", ["missing", "empty"])
def test_missing_or_empty_set_is_a_problem(tmp_path: Path, state: str) -> None:
    directory = tmp_path / "golden"
    if state == "empty":
        directory.mkdir()
    assert any("golden" in p for p in _problems(directory))


def test_file_that_is_not_utf8_is_a_problem(tmp_path: Path) -> None:
    (tmp_path / "a.toml").write_bytes(b'id = "\xff"\n')
    assert any("a.toml" in p and "UTF-8" in p for p in _problems(tmp_path))


def test_hash_ignores_comments_and_line_endings_and_changes_with_a_question(tmp_path: Path) -> None:
    item = reviewed(make_item("a", made_up_passage()))
    text = toml_text(item)

    def digest(content: bytes) -> str:
        (tmp_path / "a.toml").write_bytes(content)
        return load_items(tmp_path, reviewed=True).sha256

    base = digest(text.encode())
    assert re.fullmatch(r"[0-9a-f]{64}", base)
    assert digest(("# a note for the curator\n" + text).encode()) == base
    assert digest(text.replace("\n", "\r\n").encode()) == base
    assert digest(toml_text({**item, "question": "Invented question: another one?"}).encode()) != base
