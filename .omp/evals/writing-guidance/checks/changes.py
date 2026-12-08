#!/usr/bin/env python3
"""Check which paths a trial run changed, run from the trial copy's root.

Usage: changes.py scope [--allow PATH]...
       changes.py changed PATH...
       changes.py unchanged PATH...
       changes.py commands [--described] [--no-braces]

A path changed when it differs from $TRIAL_BASE (the commit the run started
from; HEAD when unset), committed or not, or is new and not ignored. Renames
count as a deletion and an addition. Names are read NUL-separated, so spaces
and non-ASCII characters need no quoting. A PATH ending in / stands for
everything below it; any other PATH for that file alone.

scope      nothing changed outside the --allow paths (no --allow: nothing changed)
changed    every PATH changed
unchanged  no PATH changed
commands   at least one new or changed .omp/commands/*.md exists; --described:
           each has a description as omp reads it (description.py);
           --no-braces: none contains {{, which omp's template step rejects

Exit 0 when the condition holds, 1 when it does not, 125 when git fails.
"""

from __future__ import annotations

import argparse
import importlib.util
import os
import subprocess
import sys
from pathlib import Path

NO_VERDICT = 125


def git_paths(*args: str) -> list[str]:
    out = subprocess.run(
        ["git", *args], capture_output=True, text=True, check=True
    ).stdout
    return [p for p in out.split("\0") if p]


def changed_paths() -> list[str]:
    """Paths that differ from the run's base commit, plus new untracked ones."""
    base = os.environ.get("TRIAL_BASE") or "HEAD"
    tracked = git_paths("diff", "--name-only", "--no-renames", "-z", base, "--")
    untracked = git_paths("ls-files", "--others", "--exclude-standard", "-z")
    return sorted({*tracked, *untracked})


def covers(pattern: str, path: str) -> bool:
    return path.startswith(pattern) if pattern.endswith("/") else path == pattern


def description_checker():
    path = Path(__file__).with_name("description.py")
    spec = importlib.util.spec_from_file_location("description", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def commands(changed: list[str], a: argparse.Namespace) -> list[str]:
    """Failures for the new or changed project commands."""
    files = [
        p
        for p in changed
        if Path(p).parent == Path(".omp/commands")
        and p.endswith(".md")
        and Path(p).is_file()
    ]
    print("new or changed commands:", files)
    if not files:
        return ["no new or changed .omp/commands/*.md"]
    failures = []
    if a.described:
        checker = description_checker()
        for p in files:
            try:
                checker.description(Path(p).read_text())
            except ValueError as e:
                failures.append(f"{p}: {e}")
    if a.no_braces:
        failures += [
            f"{p}: contains {{{{" for p in files if "{{" in Path(p).read_text()
        ]
    return failures


def main() -> int:
    ap = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    sub = ap.add_subparsers(dest="mode", required=True)
    sub.add_parser("scope").add_argument("--allow", action="append", default=[])
    sub.add_parser("changed").add_argument("paths", nargs="+")
    sub.add_parser("unchanged").add_argument("paths", nargs="+")
    cmd = sub.add_parser("commands")
    cmd.add_argument("--described", action="store_true")
    cmd.add_argument("--no-braces", action="store_true")
    a = ap.parse_args()
    try:
        changed = changed_paths()
    except subprocess.CalledProcessError as e:
        print(f"git {' '.join(e.cmd[1:])} failed: {e.stderr.strip()}")
        return NO_VERDICT
    if a.mode == "scope":
        failures = [
            f"out of scope: {p}"
            for p in changed
            if not any(covers(allow, p) for allow in a.allow)
        ]
    elif a.mode == "changed":
        failures = [
            f"unchanged: {w}" for w in a.paths if not any(covers(w, p) for p in changed)
        ]
    elif a.mode == "unchanged":
        failures = [
            f"changed: {p}" for p in changed if any(covers(w, p) for w in a.paths)
        ]
    else:
        failures = commands(changed, a)
    print(*failures, sep="\n")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
