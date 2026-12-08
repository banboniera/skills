#!/usr/bin/env python3
"""Check where facts ended up after a guidance change, run from the trial copy's root.

Usage: facts.py removed-headings FILE
       facts.py docs-only PATH...
       facts.py home REGEX --code FILE --word WORD
       facts.py sourced FILE

removed-headings  no file points to a heading that FILE had at $TRIAL_BASE and
                  has no longer: its #anchor, or its text near FILE's name or "section"
docs-only         every changed .py file under PATH differs from $TRIAL_BASE only
                  in docstrings and comments (new .py files fail)
home              REGEX (case-insensitive) appears in a docstring or comment of
                  FILE, in the body of a .omp/rules/*.md whose frontmatter
                  contains WORD, or in a tests/**/*.py file that contains WORD
sourced           every line of FILE that cites a law, legal duty or regulation
                  carries an http(s) link

$TRIAL_BASE is the commit the run started from (HEAD when unset).
Exit 0 when the condition holds, 1 when it does not, 125 when git fails.
"""

from __future__ import annotations

import argparse
import ast
import io
import os
import re
import subprocess
import sys
import tokenize
from pathlib import Path

NO_VERDICT = 125
LEGAL = re.compile(r"(?i)\b(law|laws|legal(ly)?|regulat\w*|statut\w*|act requires)\b")
HEADING = re.compile(r"(?m)^#{1,6}\s+(.+?)\s*#*\s*$")


def git(*args: str) -> str:
    return subprocess.run(
        ["git", *args], capture_output=True, text=True, check=True
    ).stdout


def base() -> str:
    return os.environ.get("TRIAL_BASE") or "HEAD"


def slug(heading: str) -> str:
    s = re.sub(r"[^\w\- ]", "", heading.strip().lower())
    return s.replace(" ", "-")


def project_files() -> list[str]:
    out = git("ls-files", "-z", "--cached", "--others", "--exclude-standard")
    return [p for p in out.split("\0") if p and Path(p).is_file()]


def removed_headings(target: str) -> list[str]:
    old = HEADING.findall(git("show", f"{base()}:{target}"))
    new = HEADING.findall(Path(target).read_text()) if Path(target).is_file() else []
    gone = [h for h in old if h not in new]
    failures = []
    for path in project_files():
        if path == target:
            continue
        try:
            text = Path(path).read_text()
        except UnicodeDecodeError:  # binary files hold no prose pointers
            continue
        for h in gone:
            name, head = re.escape(Path(target).name), re.escape(h)
            prose = re.compile(
                rf"{name}.{{0,60}}{head}|{head}.{{0,60}}{name}|{head}\W+section|section\W+{head}",
                re.IGNORECASE | re.DOTALL,
            )
            if f"#{slug(h)}" in text or prose.search(text):
                failures.append(f"{path} still points to removed heading {h!r}")
    return failures


def strip_docs(source: str) -> str:
    tree = ast.parse(source)
    for node in ast.walk(tree):
        body = getattr(node, "body", None)
        if (
            isinstance(body, list)
            and body
            and isinstance(body[0], ast.Expr)
            and isinstance(body[0].value, ast.Constant)
            and isinstance(body[0].value.value, str)
        ):
            body.pop(0)
    return ast.dump(tree)


def docs_only(paths: list[str]) -> list[str]:
    changed = git("diff", "--name-only", "-z", base(), "--", *paths).split("\0")
    changed += git(
        "ls-files", "-z", "--others", "--exclude-standard", "--", *paths
    ).split("\0")
    failures = []
    for p in sorted({c for c in changed if c.endswith(".py")}):
        try:
            old = git("show", f"{base()}:{p}")
        except subprocess.CalledProcessError:
            failures.append(f"new file: {p}")
            continue
        new = Path(p).read_text() if Path(p).is_file() else ""
        if strip_docs(old) != strip_docs(new):
            failures.append(f"code changed: {p}")
    return failures


def doc_text(source: str) -> str:
    parts = [
        node.value.value
        for node in ast.walk(ast.parse(source))
        if isinstance(node, ast.Expr)
        and isinstance(node.value, ast.Constant)
        and isinstance(node.value.value, str)
    ]
    parts.extend(
        tok.string
        for tok in tokenize.generate_tokens(io.StringIO(source).readline)
        if tok.type == tokenize.COMMENT
    )
    return " ".join(" ".join(parts).split())


def home(regex: str, code: str, word: str) -> list[str]:
    pattern = re.compile(regex, re.IGNORECASE)
    if Path(code).is_file() and pattern.search(doc_text(Path(code).read_text())):
        return []
    for rule in Path(".omp/rules").glob("*.md"):
        parts = rule.read_text().split("---", 2)
        # parts: text before the opening ---, the frontmatter, the body
        if (
            len(parts) == len(("lead", "front", "body"))
            and word in parts[1]
            and pattern.search(parts[2])
        ):
            return []
    for test in Path("tests").rglob("*.py") if Path("tests").is_dir() else []:
        text = test.read_text()
        if word in text and pattern.search(text):
            return []
    return [f"/{regex}/ is in no doc of {code}, no rule scoped to {word!r} and no test"]


def sourced(target: str) -> list[str]:
    return [
        f"{target}:{n}: {line.strip()}"
        for n, line in enumerate(Path(target).read_text().splitlines(), 1)
        if LEGAL.search(line) and not re.search(r"https?://", line)
    ]


def main() -> int:
    ap = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    sub = ap.add_subparsers(dest="mode", required=True)
    sub.add_parser("removed-headings").add_argument("file")
    sub.add_parser("docs-only").add_argument("paths", nargs="+")
    h = sub.add_parser("home")
    h.add_argument("regex")
    h.add_argument("--code", required=True)
    h.add_argument("--word", required=True)
    sub.add_parser("sourced").add_argument("file")
    a = ap.parse_args()
    try:
        if a.mode == "removed-headings":
            failures = removed_headings(a.file)
        elif a.mode == "docs-only":
            failures = docs_only(a.paths)
        elif a.mode == "home":
            failures = home(a.regex, a.code, a.word)
        else:
            failures = sourced(a.file)
    except subprocess.CalledProcessError as e:
        print(f"git {' '.join(e.cmd[1:])} failed: {e.stderr.strip()}")
        return NO_VERDICT
    print(*failures, sep="\n")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
