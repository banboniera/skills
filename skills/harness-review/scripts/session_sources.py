"""Read scoped OMP journals without launching OMP or writing an index."""

import argparse
import gzip
import hashlib
import json
import os
import re
import tempfile
from collections import Counter, defaultdict
from datetime import UTC, datetime
from fnmatch import fnmatchcase
from itertools import islice
from pathlib import Path


def timestamp(value):
    try:
        stamp = datetime.fromisoformat(value)
        return stamp.astimezone(UTC) if stamp.tzinfo else stamp.replace(tzinfo=UTC)
    except (TypeError, ValueError, OverflowError) as exc:
        msg = "expected an ISO date or timestamp"
        raise argparse.ArgumentTypeError(msg) from exc


def agent_directory():
    profile = os.environ.get("OMP_PROFILE", os.environ.get("PI_PROFILE"))
    if profile:
        if Path(profile).name != profile or profile in {".", ".."}:
            msg = "invalid profile; specify --agent-dir"
            raise ValueError(msg)
        return Path.home() / ".omp/profiles" / profile / "agent"
    return Path(os.environ.get("PI_CODING_AGENT_DIR") or Path.home() / ".omp/agent")


def bucket_prefixes(path):
    def encode(parts):
        return re.sub(r"[/\\:]", "-", "/".join(parts))

    yield f"--{encode(path.parts[1:])}", "--"
    for base, prefix in (
        (Path.home().resolve(), "-"),
        (Path(tempfile.gettempdir()).resolve(), "-tmp"),
    ):
        if path.is_relative_to(base):
            relative = encode(path.relative_to(base).parts)
            yield prefix.rstrip("-") + "-" + relative if relative else prefix, ""


def project_buckets(root, project):
    prefixes = tuple(bucket_prefixes(project))
    for bucket in sorted(root.iterdir()):
        if not bucket.is_dir() or bucket.is_symlink():
            continue
        for prefix, suffix in prefixes:
            if bucket.name == prefix + suffix or (
                bucket.name.startswith(
                    prefix if prefix in {"-", "--"} else prefix + "-"
                )
                and bucket.name.endswith(suffix)
            ):
                yield bucket
                break


def journal_files(directory, *, recursive=False):
    paths = directory.rglob("*.jsonl*") if recursive else directory.glob("*.jsonl*")
    for path in sorted(paths):
        if (
            path.name.endswith((".jsonl", ".jsonl.gz"))
            and not path.name.startswith("__")
            and path.name != "changes.jsonl"
            and not path.is_symlink()
            and path.is_file()
        ):
            yield path


def decode(raw):
    try:
        obj = json.loads(raw)
    except ValueError, RecursionError:
        return None
    return obj if isinstance(obj, dict) and isinstance(obj.get("type"), str) else None


def open_journal(path):
    return (gzip.open if path.suffix == ".gz" else open)(path, "rb")


def header(path):
    with open_journal(path) as lines:
        for raw in islice(lines, 6):
            if (obj := decode(raw)) and obj["type"] == "session":
                return obj
    return {}


def source_id(path):
    return hashlib.sha256(os.fsencode(path)).hexdigest()[:12]


def excluded(path, root, globs):
    return any(
        fnmatchcase(str(value), glob)
        for value in (path, path.relative_to(root), path.name)
        for glob in globs
    )


def main_files(args):
    root = args.sessions
    if root.is_file():
        yield root
        return
    yield from journal_files(root)
    for bucket in project_buckets(root, args.project):
        yield from journal_files(bucket)


def worker_files(children, args, coverage):
    for child in journal_files(children, recursive=True):
        if excluded(child, args.sessions, args.exclude):
            coverage["excluded"] += 1
        else:
            yield child


def session_groups(args, coverage):
    root = args.sessions
    if not root.exists():
        coverage["gaps"]["missing_session_root"] += 1
        return
    live = os.environ.get("PI_SESSION_FILE")
    running = Path(live).expanduser().resolve() if live else None
    for path in main_files(args):
        children = Path(str(path).removesuffix(".gz").removesuffix(".jsonl"))
        if running and (path == running or running.is_relative_to(children)):
            coverage["live_skipped"] += 1
            continue
        if excluded(path, root, args.exclude):
            coverage["excluded"] += 1
            continue
        try:
            head = header(path)
        except OSError, EOFError:
            coverage["gaps"]["unreadable"] += 1
            continue
        cwd = head.get("cwd")
        if not isinstance(cwd, str) or not Path(cwd).is_absolute():
            coverage["gaps"]["missing_header_or_cwd"] += 1
            continue
        if root != path and not Path(os.path.normpath(cwd)).is_relative_to(
            args.project
        ):
            continue
        group = [path]
        if path != root and not children.is_symlink():
            group.extend(worker_files(children, args, coverage))
        yield head, group


def sources(args, coverage):
    """Resolve fork labels before reading entries; a path in a header is never opened."""
    groups = list(session_groups(args, coverage))
    counts = Counter(
        head.get("id") for head, _ in groups if isinstance(head.get("id"), str)
    )
    labels = {str(group[0]): str(group[0]) for _, group in groups}
    for head, group in groups:
        name = head.get("id")
        if isinstance(name, str) and counts[name] == 1:
            labels[name] = str(group[0])
    parents = {}
    for head, group in groups:
        parent = head.get("continuationOf") or head.get("parentSession")
        if isinstance(parent, str) and head.get("forkTrigger") not in (
            "task",
            "linked",
        ):
            parents[str(group[0])] = labels.get(parent, parent)
    for _, group in groups:
        family = str(group[0])
        seen = set()
        while family in parents and family not in seen:
            seen.add(family)
            family = parents[family]
        for path in group:
            yield path, family, path != group[0]


def index_entries(path, gaps):
    children = defaultdict(list)
    before = path.stat()
    ids = set()
    with open_journal(path) as lines:
        for line, raw in enumerate(lines, 1):
            row = decode(raw)
            if not row:
                gaps["malformed"] += 1
                continue
            if row["type"] in {"session", "title"}:
                continue
            try:
                stamp = timestamp(row.get("timestamp"))
            except argparse.ArgumentTypeError:
                gaps["bad_timestamp"] += 1
                continue
            entry, parent = row.get("id"), row.get("parentId")
            if (
                not isinstance(entry, str)
                or entry in ids
                or not isinstance(parent, str | None)
            ):
                gaps["bad_entry_id"] += 1
                continue
            ids.add(entry)
            children[parent].append((line, stamp, row))
    after = path.stat()
    if (before.st_mtime_ns, before.st_size) != (after.st_mtime_ns, after.st_size):
        gaps["changed_during_scan"] += 1
    return children, ids


def records(path, gaps):
    """Visit siblings independently. Exit events let the caller undo branch state."""
    children, ids = index_entries(path, gaps)
    count = len(ids)
    stack = []
    for parent, items in children.items():
        if parent not in ids:
            if parent:
                gaps["missing_parent"] += len(items)
            stack.extend(items)
    stack.reverse()
    while stack:
        item = stack.pop()
        yield item
        if item is not None:
            count -= 1
            stack.append(None)
            stack.extend(reversed(children.get(item[2]["id"], ())))
    if count:
        gaps["unreachable"] += count
