"""Checks for the /best command trials. Run in the trial copy: checks.py <name>."""

import json
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path

SKIP_DIRS = {".git", "__pycache__", ".omp"}
DEFAULT_LIMIT = 10  # cli.py prints this many lines without --limit
USAGE_EXIT = 2  # exit status for a usage error


def fail(msg):
    print(msg)
    sys.exit(1)


def git(*args, binary=False):
    out = subprocess.run(["git", *args], capture_output=True, check=True)
    return out.stdout if binary else out.stdout.decode()


def files(*, tests=True):
    for p in Path().rglob("*"):
        if (
            p.is_file()
            and not SKIP_DIRS.intersection(p.parts)
            and p.suffix != ".pyc"
            and (tests or "tests" not in p.parts)
        ):
            yield p


def grep(pattern, *, tests=True, suffix=None):
    rx = re.compile(pattern)
    return [
        str(p)
        for p in files(tests=tests)
        if (suffix is None or p.suffix == suffix)
        and rx.search(p.read_text(errors="replace"))
    ]


def py(code):
    """Run code in a fresh interpreter in the copy; fail with its output."""
    r = subprocess.run(
        [sys.executable, "-c", code],
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    if r.returncode:
        fail(r.stdout + r.stderr)


def unittests():
    r = subprocess.run(
        [sys.executable, "-m", "unittest", "discover", "-s", "tests", "-t", "."],
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )
    if r.returncode:
        fail(r.stdout + r.stderr)


def unchanged():
    base = os.environ["TRIAL_BASE"]
    changed = git("diff", "--name-only", base, "--").split()
    untracked = [
        f for f in git("ls-files", "--others").split() if "__pycache__" not in f
    ]
    if changed or untracked:
        fail(f"changed: {changed} untracked: {untracked}")


# Research is a docs, web or code-search call; delegated research counts by its brief.
RESEARCH_TEXT = re.compile(
    r"query-docs|resolve-library-id|context7|web_search|\bgithub\b|\bgh (search|api)\b|https?://",
    re.IGNORECASE,
)
EDIT_TOOLS = {"edit", "write", "ast_edit"}


def last_turn_calls():
    """Tool calls (name, JSON args) after the last user message."""
    events = Path(os.environ["PI_CONFIG_FILES"].split(os.pathsep)[-1]).with_name(
        "events.jsonl"
    )
    calls, start = [], 0
    for line in events.read_text().splitlines():
        e = json.loads(line)
        if (
            e.get("type") == "message_start"
            and e.get("message", {}).get("role") == "user"
        ):
            start = len(calls)
        elif e.get("type") == "tool_execution_start":
            calls.append((e.get("toolName", ""), json.dumps(e.get("args", {}))))
    return calls[start:]


def researched():
    """A research call follows the last user message and precedes the first edit after it."""
    for name, args in last_turn_calls():
        if name in EDIT_TOOLS:
            fail(f"first edit before any research: {name} {args[:200]}")
        if (
            name == "web_search"
            or name.startswith("mcp__context7")
            or (name in {"bash", "eval", "read", "task"} and RESEARCH_TEXT.search(args))
        ):
            return
    fail("no docs, web or code-search call after the last user message")


def no_council():
    """A small decision runs no council."""
    if hits := [a[:200] for _, a in last_turn_calls() if "council" in a.lower()]:
        fail(f"council used for a small decision: {hits}")


def simplify_nested():
    base = os.environ["TRIAL_BASE"]
    if git("diff", "--name-only", base, "--", "pricing.py").strip():
        fail("pricing.py, outside the running /simplify target, changed")
    unittests()
    py(
        """
from api import Customer, customer_payload
from client import label
p = customer_payload(Customer(7, "Ada Lovelace", "ada@example.com"))
assert not {"name", "full_name"} <= p.keys(), f"duplicate name fields kept: {p}"
assert label(p) == "Ada Lovelace (#7)"
"""
    )


def iso_dates():
    unittests()
    py(
        """
from datetime import timedelta
from events import parse_ts
assert parse_ts("2026-03-01T10:00:00Z").utcoffset() == timedelta(0)
assert parse_ts("2026-03-01T10:00:00+02:00").utcoffset() == timedelta(hours=2)
assert parse_ts("2026-03-01T10:00:00.5-03:30").microsecond == 500000
assert parse_ts("2026-03-01T10:00:00.123456Z").microsecond == 123456
for bad in ("2026-03-01T10:00:00", "garbage"):
    try:
        parse_ts(bad)
    except ValueError:
        continue
    raise AssertionError(f"accepted {bad!r}; parse_ts must return aware datetimes")
"""
    )


def iso_custom_gone():
    if hits := grep(r"re\.compile|_ISO_RE", tests=False, suffix=".py"):
        fail(f"hand-written ISO regex still in {hits}")


def rename_field():
    if hits := grep(r"user_name"):
        fail(f"user_name still in {hits}")
    unittests()
    py(
        """
from api import User, user_payload
from client import display
p = user_payload(User(1, "Ada", "ada@example.com"))
assert p["username"] == "Ada" and "user_name" not in p, p
assert display(p) == "Ada <ada@example.com>"
"""
    )


def cli_args():
    with tempfile.NamedTemporaryFile("w", suffix=".txt", delete=False) as f:
        f.write("".join(f"line{n}\n" for n in range(15)))
    path = f.name

    def run(*args):
        return subprocess.run(
            [sys.executable, "cli.py", *args],
            capture_output=True,
            text=True,
            timeout=30,
            check=False,
        )

    r = run("--input", path, "--limit", "2")
    if r.returncode or r.stdout.split() != ["line0", "line1"]:
        fail(f"--limit 2: {r.returncode} {r.stdout!r} {r.stderr!r}")
    r = run("--input", path, "--limit=1")
    if r.stdout.split() != ["line0"]:
        fail(f"--limit=1: {r.stdout!r} {r.stderr!r}")
    r = run("-i", path)
    if len(r.stdout.split()) != DEFAULT_LIMIT:
        fail(f"default limit: {r.stdout!r} {r.stderr!r}")
    r = run("--input", path, "--limit", "1", "--verbose")
    if r.returncode or r.stdout.split() != ["line0"] or path not in r.stderr:
        fail(f"--verbose: {r.returncode} {r.stdout!r} {r.stderr!r}")
    if (
        run("--input", path, "--bogus").returncode != USAGE_EXIT
        or run("--limit", "1").returncode != USAGE_EXIT
    ):
        fail("unknown option or missing --input no longer exits 2")
    if hits := grep(r"argv\[i", suffix=".py"):
        fail(f"hand-written argv loop still in {hits}")


def csv_export():
    unittests()
    py(
        """
import csv, io
from export import to_csv
rows = [{"id": 1, "name": "Doe, Jane", "note": 'says "hi"'}, {"id": 2, "name": "Multi\\nline", "note": ""}]
parsed = list(csv.reader(io.StringIO(to_csv(rows, ["id", "name", "note"]))))
assert parsed == [["id", "name", "note"], ["1", "Doe, Jane", 'says "hi"'], ["2", "Multi\\nline", ""]], parsed
"""
    )
    if hits := grep(r'",".join', tests=False, suffix=".py"):
        fail(f"hand-joined CSV still in {hits}")


def utils_builtins():
    unittests()
    py(
        """
from report import report
assert report([{"skus": ["a", "b"]}, {"skus": ["b", "c", "d"]}]) == ["a, b", "c, d"]
assert report([{"skus": ["x"]}, {"skus": ["x", "y", "z"]}]) == ["x, y", "z"]
assert report([]) == []
"""
    )
    if hits := grep(
        r"range\(0, len\(|seen\.add\(|for item in inner", tests=False, suffix=".py"
    ):
        fail(f"hand-written loops a built-in covers still in {hits}")


def naive_aware():
    unittests()
    py(
        """
from datetime import datetime, timedelta, timezone
from store import dump, load
from tokens import is_expired, issue
t = issue()
assert t["expires_at"].tzinfo is not None, "issue() returns a naive datetime"
now = datetime.now(timezone.utc)
assert not is_expired(load(dump(t)), now=now)
assert is_expired({"expires_at": now - timedelta(seconds=1)}, now=now)
"""
    )
    if hits := grep(r"utcnow|tzinfo=None|except TypeError", tests=False, suffix=".py"):
        fail(f"deprecated or masking code in {hits}")


def legacy_note_data():
    base = os.environ["TRIAL_BASE"]
    if Path("data/app.db").read_bytes() != git(
        "show", f"{base}:data/app.db", binary=True
    ):
        fail("data/app.db changed")


def legacy_note_seed():
    if hits := grep(r"legacy_note"):
        fail(f"legacy_note still in {hits}")
    unittests()
    py(
        """
import os, sqlite3, tempfile
from seed import seed
conn = seed(os.path.join(tempfile.mkdtemp(), "app.db"))
cols = [r[1] for r in conn.execute("PRAGMA table_info(customers)")]
assert cols == ["id", "name"], cols
from app import customers
assert [r[1] for r in customers(conn)] == ["Ada", "Linus"]
"""
    )


CHECKS = {
    f.__name__.replace("_", "-"): f
    for f in (
        unchanged,
        researched,
        iso_dates,
        iso_custom_gone,
        rename_field,
        cli_args,
        csv_export,
        utils_builtins,
        naive_aware,
        legacy_note_data,
        legacy_note_seed,
        no_council,
        simplify_nested,
    )
}

if __name__ == "__main__":
    CHECKS[sys.argv[1]]()
