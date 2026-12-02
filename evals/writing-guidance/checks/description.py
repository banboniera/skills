#!/usr/bin/env python3
"""Check the description in a SKILL.md frontmatter as omp parses it.

Usage: description.py SKILL.md [--max N] [--contains WORD]...

The frontmatter and its description are read with trial.py's own frontmatter
and parse_description (from $TRIAL_SCRIPTS, else the testing-guidance skill in
this repository), which read them as omp does: the frontmatter starts with ---
and ends at the first later line that starts with ---; values are YAML 1.2,
an ambiguous `key: a: b` value is quoted and retried, and frontmatter that is
still invalid is read one `key: value` line at a time, losing multi-line
values. Quotes, plain multi-line values and block scalars count as their
value, and the length, measured with whitespace runs collapsed to one space,
is the one trial.py hint measures. --contains matches case-insensitively.
Exit 0 when the description omp reads is a nonempty string meeting every
option; 1 otherwise, including a file that does not start with --- and one
with no later line starting with ---.
"""

from __future__ import annotations

import argparse
import importlib.util
import os
import sys
from functools import cache
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from types import ModuleType


@cache
def trial() -> ModuleType:
    """trial.py from $TRIAL_SCRIPTS, or from the testing-guidance skill beside these evals."""
    scripts = os.environ.get("TRIAL_SCRIPTS") or (
        Path(__file__).resolve().parents[3] / "skills/testing-guidance/scripts"
    )
    spec = importlib.util.spec_from_file_location("trial", Path(scripts, "trial.py"))
    module = importlib.util.module_from_spec(spec)
    sys.modules["trial"] = module
    spec.loader.exec_module(module)
    return module


def description(text: str) -> str:
    """The frontmatter description, whitespace-collapsed; ValueError when it is missing or invalid."""
    t = trial()
    front = t.frontmatter(text)
    if not front:
        # trial.frontmatter returns "" both when the file does not open with --- and when
        # nothing closes it; a closing line appended tells the two apart by omp's own rules.
        closed = t.frontmatter(f"{text}\n---")
        msg = (
            "frontmatter not closed: no later line starts with ---"
            if closed
            else "no frontmatter: the file must start with ---"
        )
        raise ValueError(msg)
    value = t.parse_description(front)
    if not value.strip():
        msg = "description is missing or not a nonempty string"
        raise ValueError(msg)
    return " ".join(value.split())


def main() -> int:
    ap = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    ap.add_argument("skill")
    ap.add_argument("--max", type=int)
    ap.add_argument("--contains", action="append", default=[])
    a = ap.parse_args()
    try:
        value = description(Path(a.skill).read_text())
    except (OSError, ValueError) as e:
        print(f"{a.skill}: {e}")
        return 1
    print(f"{len(value)} characters: {value}")
    failures = (
        [f"longer than {a.max} characters"]
        if a.max is not None and len(value) > a.max
        else []
    )
    failures += [
        f"does not contain {w!r}" for w in a.contains if w.lower() not in value.lower()
    ]
    print(*failures, sep="\n")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
