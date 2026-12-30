"""Golden items and candidates: one TOML file per item, loaded and validated as a set (plan.md#Golden files)."""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Annotated, Any

from pydantic import AfterValidator, BaseModel, ConfigDict, Field, ValidationError

from offshore_rag.evaluation import read_toml, validation_problems

MAX_PASSAGE_WORDS = 40  # a `fixed_words` window always holds a passage of this size whole
_REVIEW_FIELDS = ("reviewed_by", "reviewed_at")


def _not_blank(value: str) -> str:
    if not value.strip():
        raise ValueError("must not be blank")
    return value


def _short_enough(value: str) -> str:
    words = len(value.split())
    if words > MAX_PASSAGE_WORDS:
        raise ValueError(f"has {words} words; a passage has at most {MAX_PASSAGE_WORDS}")
    return value


Text = Annotated[str, AfterValidator(_not_blank)]


class Passage(BaseModel):
    """A contiguous quote from one page of a document."""

    model_config = ConfigDict(extra="forbid", strict=True, frozen=True)

    source_url: Text
    sha256: Text
    page: int = Field(ge=1)
    text: Annotated[Text, AfterValidator(_short_enough)]


class GoldenItem(BaseModel):
    """A question with the passages that answer it, or the mark that the corpus does not support it."""

    model_config = ConfigDict(extra="forbid", strict=True, frozen=True)

    id: Text
    question: Text
    # TOML gives a list, which a strict model does not take for a tuple.
    passages: Annotated[tuple[Passage, ...], Field(strict=False)] = ()
    unsupported: bool = False
    reference_answer: str | None = None
    reviewed_by: Text | None = None
    reviewed_at: date | None = None


@dataclass(frozen=True)
class GoldenSet:
    items: tuple[GoldenItem, ...]  # in id order
    sha256: str  # of the parsed items: comments and line endings do not change it


class GoldenSetError(Exception):
    """The set cannot be used. `problems` has one message per problem, with its file and item id."""

    def __init__(self, problems: list[str]) -> None:
        super().__init__("; ".join(problems))
        self.problems = problems


def load_items(path: Path, *, reviewed: bool) -> GoldenSet:
    """Load one item file, or every `*.toml` of a directory. Raises `GoldenSetError` with all the problems.

    `reviewed` is for the golden set, whose items have to say who reviewed them and when.
    """
    files = sorted(path.glob("*.toml")) if path.is_dir() else [path]
    if not path.exists():
        raise GoldenSetError([f"{path}: not found"])
    if not files:
        raise GoldenSetError([f"{path}: it has no item files (*.toml)"])

    items: list[GoldenItem] = []
    problems: list[str] = []
    ids: dict[str, Path] = {}
    questions: dict[str, str] = {}
    for file in files:
        try:
            raw = read_toml(file)
        except ValueError as e:
            problems.append(f"{file}: {e}")
            continue
        item_id = raw.get("id")
        label = f"{file} ({item_id})" if isinstance(item_id, str) and item_id.strip() else str(file)
        found = _item_problems(raw, reviewed)
        try:
            item = GoldenItem.model_validate(raw)
        except ValidationError as e:
            found = validation_problems(e) + found
        else:
            items.append(item)
        # Repetitions are looked for in the raw values, so that an item with other problems counts too.
        if isinstance(item_id, str) and item_id.strip():
            if item_id in ids:
                found.append(f"id: repeated, already used in {ids[item_id]}")
            ids.setdefault(item_id, file)
        question = raw.get("question")
        if isinstance(question, str) and question.strip():
            key = " ".join(question.split()).casefold()
            if key in questions:
                found.append(f"question: the same as the one of {questions[key]}")
            questions.setdefault(key, label)
        problems.extend(f"{label}: {problem}" for problem in found)
    if problems:
        raise GoldenSetError(problems)
    ordered = tuple(sorted(items, key=lambda i: i.id))
    return GoldenSet(ordered, _content_hash(ordered))


def _item_problems(raw: dict[str, Any], reviewed: bool) -> list[str]:
    """The rules that involve more than one field, or where the file is."""
    problems = []
    passages = raw.get("passages")
    unsupported = raw.get("unsupported") is True
    if passages and unsupported:
        problems.append("it has passages and is marked `unsupported` at once")
    if not passages and not unsupported:
        problems.append("it has no passages and is not marked `unsupported = true`")
    if reviewed:
        problems.extend(f"{key}: required in a golden item" for key in _REVIEW_FIELDS if key not in raw)
    return problems


def _content_hash(items: tuple[GoldenItem, ...]) -> str:
    canonical = json.dumps(
        [item.model_dump(mode="json") for item in items], sort_keys=True, ensure_ascii=False, separators=(",", ":")
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()
