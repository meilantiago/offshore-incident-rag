"""Evaluation of retrieval on the golden set (spec 004): what its input files share."""

from __future__ import annotations

import tomllib
from pathlib import Path
from typing import Any

from pydantic import ValidationError


def read_toml(path: Path) -> dict[str, Any]:
    """Parse a TOML file. Raises `ValueError` with the reason it cannot be read."""
    try:
        return tomllib.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError as e:
        raise ValueError("file not found") from e
    except OSError as e:
        raise ValueError(f"cannot read the file ({e.strerror})") from e
    except UnicodeDecodeError as e:
        raise ValueError("the file is not valid UTF-8") from e
    except tomllib.TOMLDecodeError as e:
        raise ValueError(f"invalid TOML ({e})") from e


def validation_problems(error: ValidationError) -> list[str]:
    """One message per error of a model with `extra="forbid"`, each with the key it is about."""
    problems = []
    for detail in error.errors():
        where = ".".join(str(part + 1) if isinstance(part, int) else part for part in detail["loc"])
        message = "unknown key" if detail["type"] == "extra_forbidden" else detail["msg"]
        problems.append(f"{where}: {message}")
    return problems
